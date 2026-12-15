import type { PrintHistoryJob, PrintOutcome } from "@/lib/api";

export const outcomeLabels: Record<PrintOutcome, string> = {
  active: "In progress / awaiting status",
  likely_completed: "Likely completed",
  cancelled: "Cancelled",
  unknown: "Stopped / unknown",
};

export function countsByFile(jobs: PrintHistoryJob[]) {
  const counts = new Map<string, { attempts: number; completed: number }>();
  for (const job of jobs) {
    const count = counts.get(job.filename) ?? { attempts: 0, completed: 0 };
    count.attempts++;
    if (job.outcome === "likely_completed") count.completed++;
    counts.set(job.filename, count);
  }
  return counts;
}

export function durationSeconds(job: PrintHistoryJob): number {
  return job.ended_at == null ? 0 : Math.max(0, job.ended_at - job.started_at);
}

// Prevent filenames being treated as spreadsheet formulae.
function csvCell(value: string | number): string {
  let safe = String(value);
  if (/^[\s]*[=+@-]|^[\t\r]/.test(safe)) safe = "'" + safe;
  return '"' + safe.replace(/"/g, '""') + '"';
}

export function historyCsv(jobs: PrintHistoryJob[]): string {
  const rows = [
    ["Filename", "Start (UTC)", "End (UTC)", "Outcome", "Duration (seconds)", "Observed layers", "Total layers"],
    ...jobs.map((job) => [
      job.filename,
      new Date(job.started_at * 1000).toISOString(),
      job.ended_at == null ? "" : new Date(job.ended_at * 1000).toISOString(),
      outcomeLabels[job.outcome],
      durationSeconds(job),
      job.observed_layers,
      job.total_layers,
    ]),
  ];
  return rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}
