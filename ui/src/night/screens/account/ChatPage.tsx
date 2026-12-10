import { useApp } from "../../data/AppData";
import { useCrumb } from "../../shell/Shell";
import { useMina } from "../../shell/mina";

/** #chat: Mina full screen. The shell's Mina panel renders into this dock (#341). */
export default function ChatPage() {
  const { k12 } = useApp();
  const { setDock } = useMina();
  useCrumb([k12 ? "Trò chuyện với Mina" : "Chat with Mina"]);
  return <div className="acc-dock" ref={setDock} />;
}
