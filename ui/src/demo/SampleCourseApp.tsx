import { useState } from "react";
import CoreApp from "../CoreApp";
import { installSampleTransport } from "../api/backend";
import { sampleRequest } from "./sampleRequest";

export default function SampleCourseApp() {
  const [sample, setSample] = useState(() =>
    new URLSearchParams(location.search).has("sample"),
  );
  installSampleTransport(sampleRequest);
  function switchView() {
    const url = new URL(location.href);
    url.search = sample ? "" : "?sample=1";
    url.hash = "#library";
    history.replaceState(null, "", url);
    setSample(!sample);
  }
  return (
    <CoreApp
      key={String(sample)}
      mock={!sample}
      sample={sample}
      switchSample={switchView}
    />
  );
}
