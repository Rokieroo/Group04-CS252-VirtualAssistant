import { useEffect, useRef } from "react";
import { useLivingGraph } from "../graph/LivingGraph";
import { clearDrafts } from "../screens/entry/drafts";
import { useApp } from "./AppData";

/**
 * Ends the previous learner's work when their session ends: a running build (which would
 * re-add their nodes), the background graph and any unconfirmed syllabus drafts.
 */
export function useEndSessionWork() {
  const app = useApp();
  const { engine, abortGenesis } = useLivingGraph();
  const signedIn = Boolean(app.token);
  // Signed out (sign-out or an expired session): drop the previous learner's graph at once.
  // The provider stays mounted behind the sign-in page, so its titles would otherwise remain.
  useEffect(() => {
    if (!signedIn) {
      abortGenesis(); // a running build must not re-add the previous learner's nodes
      engine.clear();
      clearDrafts(); // nor leave their unconfirmed syllabus for the next learner
    }
  }, [signedIn, engine, abortGenesis]);
  // Any other session change (a new token without a sign-out in between) ends the previous
  // learner's build and drafts too.
  const sessionGen = app.session;
  const seenGen = useRef(sessionGen);
  useEffect(() => {
    if (seenGen.current === sessionGen) return;
    seenGen.current = sessionGen;
    abortGenesis();
    engine.clear();
    clearDrafts();
  }, [sessionGen, engine, abortGenesis]);
}
