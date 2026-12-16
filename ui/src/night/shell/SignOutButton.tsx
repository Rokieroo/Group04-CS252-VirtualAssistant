import { useState } from "react";
import { useApp } from "../data/AppData";
import { Button, Modal } from "../ui/kit";

/** Sign out, after a confirmation: one stray click must not end the session. Used by the top bar and Settings. */
export function SignOutButton({ variant, disabled }: { variant: "ghost" | "danger"; disabled?: boolean }) {
  const { k12, signOut } = useApp();
  const [asking, setAsking] = useState(false);
  const label = k12 ? "Đăng xuất" : "Sign out";
  const title = k12 ? "Đăng xuất khỏi Pathly?" : "Sign out of Pathly?";
  return (
    <>
      <Button sm variant={variant} disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </Button>
      {asking && (
        <Modal title={title} onClose={() => setAsking(false)}>
          <div className="stack">
            <div>
              <h3>{title}</h3>
              <p className="muted" style={{ fontSize: 13, margin: "4px 0 0" }}>
                {k12 ? "Bạn có thể đăng nhập lại bất cứ lúc nào." : "You can sign back in any time."}
              </p>
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              {/* Cancel comes first, so the dialog opens with focus on the safe choice. */}
              <Button variant="ghost" onClick={() => setAsking(false)}>
                {k12 ? "Huỷ" : "Cancel"}
              </Button>
              <Button
                variant="danger"
                onClick={() => {
                  setAsking(false);
                  signOut();
                }}
              >
                {label}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
