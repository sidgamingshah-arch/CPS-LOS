package com.helix.portfolio.reports;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.function.Supplier;

/**
 * A dataset is a named projection of one source into a list of typed,
 * whitelisted rows. The projection function is the only access point — the
 * engine never reflects on entity fields or builds dynamic queries from user
 * input. Adding a new dataset = one entry in the registry.
 *
 * <p>Theme M: a SCOPED dataset ({@link #scoped}) names the owners' reads it is built from ({@code sources}) and a
 * {@link ScopeRule}: its rows are narrowed to the reader's {@link ReportScope} before anything is filtered or counted.
 * A legacy dataset ({@link #of}) has no scope rule and reads exactly as before.</p>
 */
public record DatasetSpec(
        String key,
        String label,
        Map<String, FieldSpec> fields,
        Function<ReadContext, List<Map<String, Object>>> reader,
        List<String> sources,
        ScopeRule scope
) {
    public static DatasetSpec of(String key, String label, List<FieldSpec> fields,
                                  Supplier<List<Map<String, Object>>> rows) {
        return new DatasetSpec(key, label, byName(fields), ctx -> rows.get(), List.of(), null);
    }

    public static DatasetSpec scoped(String key, String label, List<String> sources, ScopeRule scope,
                                     List<FieldSpec> fields, Function<ReadContext, List<Map<String, Object>>> rows) {
        return new DatasetSpec(key, label, byName(fields), rows, List.copyOf(sources), scope);
    }

    private static Map<String, FieldSpec> byName(List<FieldSpec> fields) {
        Map<String, FieldSpec> byName = new LinkedHashMap<>();
        for (FieldSpec f : fields) byName.put(f.name(), f);
        return byName;
    }

    /** The rows this reader may see: every row of an unscoped dataset, the reader's scope of a scoped one. */
    public List<Map<String, Object>> read(ReadContext ctx) {
        if (scope == null) return reader.apply(ctx);
        ReportScope s = ctx.scope();                     // resolved (and refused, 403) BEFORE any source is read
        List<Map<String, Object>> all = reader.apply(ctx);
        if (s.bankwide()) return all;
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> r : all) if (scope.admits(r, s)) out.add(r);
        return out;
    }
}
