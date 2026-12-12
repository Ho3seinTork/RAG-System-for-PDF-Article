import { useMemo, useState } from "react";
import { post } from "../lib/api";
import type { BusEvent, Job } from "../lib/types";

export default function ActivityDrawer({ events, jobs, onClose }: { events: BusEvent[]; jobs: Job[]; onClose: () => void }) {
  const [showDebug, setShowDebug] = useState(false);
  const [filter, setFilter] = useState("");
  const logs = useMemo(
    () => events.filter((e) => (e.kind === "log" || e.kind === "runtime" || e.kind === "download") && (showDebug || e.level !== "debug") && (!filter || e.message.toLowerCase().includes(filter.toLowerCase()))).slice(-400),
    [events, showDebug, filter],
  );
  const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const recent = jobs.filter((j) => j.status !== "running" && j.status !== "queued").slice(0, 8);
  return (
    <div className="activity">
      <div className="activity-head">
        <b>فعالیت</b>
        <span className="muted small">هر کاری که اپ انجام می‌دهد اینجا لحظه‌به‌لحظه دیده می‌شود.</span>
        <span className="spacer" />
        <input className="filter small" placeholder="فیلتر" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <label className="toggle small"><input type="checkbox" checked={showDebug} onChange={(e) => setShowDebug(e.target.checked)} /> لاگ کامل llama.cpp</label>
        <button className="ghost" onClick={onClose}>×</button>
      </div>
      <div className="activity-body">
        <div className="jobs">
          {active.length === 0 && <div className="muted small">کار فعالی نیست.</div>}
          {[...active, ...recent].map((j) => (
            <div key={j.id} className={`job j-${j.status}`}>
              <div className="job-row">
                <span className="job-title" dir="auto">{j.title}</span>
                <span className="spacer" />
                <span className="mono small">{j.status}</span>
                {(j.status === "running" || j.status === "queued") && <button className="ghost tiny" onClick={() => post(`/api/jobs/${j.id}/cancel`)}>لغو</button>}
              </div>
              {j.total > 0 && <div className="bar"><i style={{ width: `${Math.round((100 * j.done) / j.total)}%` }} /></div>}
              <div className="muted small" dir="ltr">{j.error || j.step}</div>
            </div>
          ))}
        </div>
        <pre className="log" dir="ltr">
          {logs.map((e) => (
            <div key={e.id} className={`lv-${e.level || "info"}`}>
              <span className="muted">{new Date(e.ts * 1000).toLocaleTimeString()}</span> <span className="src">[{e.source || e.kind}]</span> {e.message || downloadLine(e)}
            </div>
          ))}
        </pre>
      </div>
    </div>
  );
}

function downloadLine(e: BusEvent) {
  if (e.kind === "download" && e.total) return `${e.file}: ${(e.received / 1048576).toFixed(0)} / ${(e.total / 1048576).toFixed(0)} MB`;
  return "";
}
