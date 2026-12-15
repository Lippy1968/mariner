import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, History as HistoryIcon, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, formatTime, type PrintOutcome } from "@/lib/api";
import { countsByFile, durationSeconds, historyCsv, outcomeLabels } from "@/lib/printHistory";

function dateLabel(seconds: number | null): string {
  return seconds == null ? "—" : new Date(seconds * 1000).toLocaleString();
}

export default function History() {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<PrintOutcome | "all">("all");
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["printHistory"],
    queryFn: () => api.printHistory(),
    refetchInterval: 10000,
  });
  const jobs = data?.jobs ?? [];
  const counts = countsByFile(jobs);
  const filtered = jobs.filter(
    (job) =>
      job.filename.toLowerCase().includes(search.trim().toLowerCase()) &&
      (filter === "all" || job.outcome === filter),
  );
  const totalDuration = jobs.reduce((total, job) => total + durationSeconds(job), 0);

  function exportCsv() {
    const blob = new Blob([historyCsv(filtered)], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "mariner-print-history.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    // Some browsers start downloads asynchronously.
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <main className="container space-y-6 py-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Print History</h1>
          <p className="text-sm text-muted-foreground">Recorded jobs, print counts and dates</p>
        </div>
        <Button variant="outline" onClick={exportCsv} disabled={!filtered.length}>
          <Download /> Export CSV
        </Button>
      </div>

      {isLoading ? (
        <p role="status" className="text-muted-foreground">Loading print history…</p>
      ) : isError ? (
        <div className="rounded-lg border p-6">
          <p>Could not load print history.</p>
          <Button onClick={() => refetch()} variant="outline" className="mt-3">Retry</Button>
        </div>
      ) : !data?.enabled ? (
        <p className="rounded-lg border p-6">Print history recording is disabled or unavailable.</p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {[
              ["Recorded attempts", jobs.length],
              ["Likely completed", jobs.filter((job) => job.outcome === "likely_completed").length],
              ["Distinct files", counts.size],
              ["Recorded job time", formatTime(totalDuration)],
            ].map(([label, value]) => (
              <div key={label} className="rounded-lg border bg-card p-4">
                <p className="text-xs text-muted-foreground">{label}</p>
                <p className="mt-1 font-mono text-2xl font-semibold">{value}</p>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative min-w-[180px] flex-1">
              <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
              <input aria-label="Search filenames" placeholder="Search filenames" className="h-10 w-full rounded-md border border-input bg-background pl-9 pr-3 text-sm" value={search} onChange={(event) => setSearch(event.target.value)} />
            </div>
            <select aria-label="Filter outcome" value={filter} onChange={(event) => setFilter(event.target.value as PrintOutcome | "all")} className="h-10 rounded-md border border-input bg-background px-3 text-sm">
              <option value="all">All outcomes</option>
              {Object.entries(outcomeLabels).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>
          {filtered.length === 0 ? (
            <div className="rounded-lg border bg-card p-10 text-center text-muted-foreground">
              <HistoryIcon className="mx-auto mb-3 h-8 w-8" />
              {jobs.length ? "No matching jobs." : "No print jobs recorded yet. History is recorded even when this page is closed."}
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border bg-card">
              <table className="w-full text-left text-sm">
                <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    {["File", "Started", "Ended", "Outcome", "Duration", "File attempts", "Likely completed"].map((label) => (
                      <th scope="col" className="whitespace-nowrap px-4 py-3 font-medium" key={label}>{label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {filtered.map((job) => (
                    <tr key={job.id}>
                      <td className="max-w-[320px] break-all px-4 py-3 font-medium">{job.filename}</td>
                      <td className="whitespace-nowrap px-4 py-3">{dateLabel(job.started_at)}</td>
                      <td className="whitespace-nowrap px-4 py-3">{dateLabel(job.ended_at)}</td>
                      <td className="whitespace-nowrap px-4 py-3">
                        <span className={job.outcome === "likely_completed" ? "text-success" : job.outcome === "cancelled" ? "text-destructive" : "text-muted-foreground"}>{outcomeLabels[job.outcome]}</span>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3">{job.ended_at == null ? "—" : formatTime(durationSeconds(job))}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{counts.get(job.filename)?.attempts}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{counts.get(job.filename)?.completed}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="text-xs text-muted-foreground">Counts include retained records only. Dates are observed printer times, not exact command times; job duration includes pauses. Completion is estimated from firmware readings and does not guarantee a successful physical print.</p>
        </>
      )}
    </main>
  );
}
