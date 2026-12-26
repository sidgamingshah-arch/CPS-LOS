import { useState } from "react";
import { auth, type LoginResult } from "./api";
import { Button, Field, Modal } from "./ui";

/**
 * U4 lane d: the first sign-in with an initial credential. The server answered `passwordChangeRequired`, with a short
 * initial session; the person sets their own password before the app opens. The initial token and every password live
 * only in this dialog's state (never sessionStorage, the query cache or a URL), and are dropped when it closes. The
 * change is sent with the initial token as the bearer (`auth.changePassword`); a refusal is the server's own sentence.
 * On success the fresh sign-in is handed to `onDone`, the initial one having been signed out by the server.
 */
export default function SetPasswordDialog({ initial, currentPassword, onDone, onCancel }: {
  initial: LoginResult;
  currentPassword: string;
  onDone: (fresh: LoginResult) => void;
  onCancel: () => void;
}) {
  const [current, setCurrent] = useState(currentPassword);
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit() {
    if (busy) return;
    setErr(null);
    if (next !== again) { setErr("The two new passwords are not the same."); return; }
    if (next.length < 12) { setErr("The new password must be at least 12 characters."); return; }
    setBusy(true);
    try {
      const fresh = await auth.changePassword(initial.token, current, next);
      onDone(fresh);
    } catch (e: any) {
      setErr(e?.message || "The password could not be set.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="Set your own password" busy={busy} onClose={onCancel}
      sub="You signed in with an initial password from your access administrator. Choose your own before you continue.">
      <form data-set-password onSubmit={(e) => { e.preventDefault(); e.stopPropagation(); submit(); }}>
        <Field label="Initial password">
          <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)}
            autoComplete="current-password" />
        </Field>
        <Field label="New password" hint="At least 12 characters; not your user name, not the initial password.">
          <input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoFocus
            autoComplete="new-password" />
        </Field>
        <Field label="New password again">
          <input type="password" value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" />
        </Field>
        {err && <div className="alert err" role="alert">{err}</div>}
        <div className="mt-12">
          <Button type="submit" busy={busy}>Set password and continue</Button>
        </div>
      </form>
    </Modal>
  );
}
