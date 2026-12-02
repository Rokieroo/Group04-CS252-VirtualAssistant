import { useState } from "react";
import CoreApp from "../CoreApp";
import { installSampleTransport } from "../api/backend";
import {
  isRecordedSampleSearch,
  offlinePreviewRequest,
  sampleRequest,
} from "./sampleRequest";

export default function SampleCourseApp() {
  const [sample, setSample] = useState(() => {
    const params = new URLSearchParams(location.search);
    return params.has("sample") || isRecordedSampleSearch(location.search);
  });
  installSampleTransport(
    sample ? sampleRequest : offlinePreviewRequest,
    sample,
  );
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
