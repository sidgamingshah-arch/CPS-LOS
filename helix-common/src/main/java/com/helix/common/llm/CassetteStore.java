package com.helix.common.llm;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.FileTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.UnaryOperator;

/**
 * Reads and writes cassette files for the recorded-provider lane (KNOWN-DEFECTS D5; format in
 * {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md} §5.3).
 *
 * <p>One file per capability, {@code <dir>/<capability>.json}. A capability is hosted by one service,
 * so each file has one writer; a write still takes an in-JVM lock and a file lock, and replaces the
 * file atomically (temp file, then move), so a reader never sees half a cassette.</p>
 *
 * <p>What a cassette holds is the normalised prompt pair, the answer and the recorded token usage.
 * It never holds the API key, a header or the base-url: the store is only ever handed a request's
 * prompts and a result's text, so it has nothing else to write.</p>
 *
 * <p>Two side logs, appended under a file lock because every service in a lane shares the directory:
 * {@code _misses.jsonl} (a replay that found no answer, with the normalised prompt for diagnosis) and
 * {@code _shape_hits.jsonl} (a replay answered only by the SHAPE tier, so a lane report can count them).</p>
 */
public final class CassetteStore {

    private static final Logger log = LoggerFactory.getLogger(CassetteStore.class);
    public static final int SCHEMA = 1;
    public static final String MISSES = "_misses.jsonl";
    public static final String SHAPE_HITS = "_shape_hits.jsonl";
    public static final String LOCK = ".cassette.lock";

    private static final Map<Path, Object> JVM_LOCKS = new ConcurrentHashMap<>();
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(SerializationFeature.INDENT_OUTPUT)
            .setSerializationInclusion(JsonInclude.Include.NON_NULL);

    private final Path dir;
    private final Map<Path, Loaded> cache = new ConcurrentHashMap<>();

    private record Loaded(FileTime mtime, long size, CassetteFile file) {
    }

    public CassetteStore(Path dir) {
        this.dir = dir.toAbsolutePath().normalize();
    }

    public Path dir() {
        return dir;
    }

    /** {@code <dir>/<capability>.json}; anything outside {@code [A-Za-z0-9._-]} in the name becomes {@code _}. */
    public Path fileFor(String capability) {
        String c = capability == null || capability.isBlank() ? "unknown" : capability;
        return dir.resolve(c.replaceAll("[^A-Za-z0-9._-]", "_") + ".json");
    }

    /** The cassette for a capability, or null when there is none (or it cannot be read, which is logged). */
    public CassetteFile load(String capability) {
        Path f = fileFor(capability);
        try {
            if (!Files.isRegularFile(f)) {
                return null;
            }
            FileTime mt = Files.getLastModifiedTime(f);
            long size = Files.size(f);
            Loaded l = cache.get(f);
            if (l != null && l.mtime().equals(mt) && l.size() == size) {
                return l.file();
            }
            CassetteFile cf = JSON.readValue(f.toFile(), CassetteFile.class);
            if (cf.entries == null) {
                cf.entries = new ArrayList<>();
            }
            cache.put(f, new Loaded(mt, size, cf));
            return cf;
        } catch (Exception e) {
            log.warn("cassette {} unreadable ({}); treating it as absent", f, e.toString());
            return null;
        }
    }

    /**
     * Read-modify-write one capability's cassette under both locks. {@code fn} receives the current file
     * (null when absent) and returns the file to write, or null to write nothing.
     */
    public void update(String capability, UnaryOperator<CassetteFile> fn) throws IOException {
        Path f = fileFor(capability);
        Files.createDirectories(dir);
        Object jvmLock = JVM_LOCKS.computeIfAbsent(f, k -> new Object());
        synchronized (jvmLock) {
            // One persistent lock file per directory, never deleted: deleting a lock file after release
            // lets a waiter and a newcomer lock two different inodes at once.
            try (FileChannel ch = FileChannel.open(dir.resolve(LOCK), StandardOpenOption.CREATE, StandardOpenOption.WRITE);
                 FileLock ignored = ch.lock()) {
                CassetteFile current = Files.isRegularFile(f) ? JSON.readValue(f.toFile(), CassetteFile.class) : null;
                if (current != null && current.entries == null) {
                    current.entries = new ArrayList<>();
                }
                CassetteFile next = fn.apply(current);
                if (next == null) {
                    return;
                }
                Path tmp = Files.createTempFile(dir, f.getFileName().toString(), ".tmp");
                try {
                    JSON.writeValue(tmp.toFile(), next);
                    Files.move(tmp, f, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                } finally {
                    Files.deleteIfExists(tmp);
                }
                cache.remove(f);
            }
        }
    }

    /** Append one JSON line to a side log ({@link #MISSES}, {@link #SHAPE_HITS}). Never throws. */
    public void appendLine(String fileName, Map<String, Object> line) {
        try {
            Files.createDirectories(dir);
            byte[] bytes = (new ObjectMapper().writeValueAsString(line) + "\n").getBytes(StandardCharsets.UTF_8);
            try (FileChannel ch = FileChannel.open(dir.resolve(fileName), StandardOpenOption.CREATE,
                    StandardOpenOption.WRITE, StandardOpenOption.APPEND);
                 FileLock ignored = ch.lock()) {
                ch.write(ByteBuffer.wrap(bytes));
            }
        } catch (Exception e) {
            log.warn("cassette side log {} not written: {}", fileName, e.toString());
        }
    }

    // ------------------------------------------------------------------ format (§5.3)

    /** One capability's cassette: a provenance header and the recorded answers. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public static class CassetteFile {
        public int schema = SCHEMA;
        public String capability;
        public Source source;
        public List<Entry> entries = new ArrayList<>();
    }

    /**
     * Where the answers came from. {@code origin} is what the operator declared
     * ({@code REAL_PROVIDER}, {@code SYNTHETIC_REAL_SHAPED}, {@code MOCK}, else {@code UNDECLARED}):
     * only a {@code REAL_PROVIDER} cassette can close D5a, and a lane report prints this header.
     * {@code provider} is the provider TYPE that answered (never its base-url); {@code model} is the
     * operator's label, never the provider's model identifier.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public static class Source {
        public String origin;
        public String provider;
        public String model;
        public String recordedAt;
        public String note;
        public String normaliser;
    }

    /**
     * One recorded answer. {@code system} / {@code user} are NORMALISED ({@link PromptNormaliser});
     * {@code text} is stored with the prompt's references replaced by their tokens, so a replay binds
     * them to the current run. {@code ambiguous} marks a key that recorded two different answers; a
     * replay refuses it rather than pick one.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public static class Entry {
        public String key;
        public String shapeKey;
        public String system;
        public String user;
        public String text;
        public String model;
        public Usage usage;
        public Boolean ambiguous;
        public Integer variants;
        public String recordedAt;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public static class Usage {
        public int promptTokens;
        public int completionTokens;
        public int totalTokens;
    }
}
