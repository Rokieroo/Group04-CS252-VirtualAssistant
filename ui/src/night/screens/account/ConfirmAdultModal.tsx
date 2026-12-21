import { Button, Modal } from "../../ui/kit";
import { adultConfirmCopy } from "./companion";

/** Shared 18+ confirmation dialog before enabling Girlfriend mode (Settings & Mina panel). */
export function ConfirmAdultModal({
  vi,
  disabled = false,
  onCancel,
  onConfirm,
}: {
  vi: boolean;
  disabled?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const copy = adultConfirmCopy(vi);
  return (
    <Modal title={copy.title} onClose={onCancel}>
      <div className="stack">
        <div>
          <h3>{copy.title}</h3>
          <p className="muted" style={{ fontSize: 13, margin: "4px 0 0" }}>
            {copy.body}
          </p>
        </div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          {/* Cancel comes first, so the dialog opens with focus on the safe choice. */}
          <Button variant="ghost" onClick={onCancel}>
            {copy.cancel}
          </Button>
          <Button disabled={disabled} onClick={onConfirm}>
            {copy.confirm}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
