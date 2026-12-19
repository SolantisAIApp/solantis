'use client';

/*
  ResultsContent — review panel rendered by TaskRunShell on SUCCESS.

  Displays: avg confidence, run summary, optional markdown summary,
  source stats, confidence slider, preview table, and actions.

  Actions: "Reject" (opens FeedbackRejectModal) and "Accept & Download"
  (opens DownloadModal).
*/

import { useState } from 'react';
import { Download, X } from 'lucide-react';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import TableDisplay from '@/components/table-display';
import RunSummary from '@/components/run-summary';
import TextSummary from '@/components/text-summary';
import SourceStats from '@/components/source-stats';
import ConfidenceThreshold from '@/components/confidence-threshold';
import FeedbackRejectModal from '@/components/feedback-reject-modal';
import DownloadModal from '@/components/download-modal';
import type {
  CellMeta,
  TaskResult,
  TaskResultResponse,
} from '@/lib/types/task-result';

function countCells(
  cellMeta: Record<string, Record<string, CellMeta>>,
  minConfidence: number
): { filled: number; active: number } {
  let filled = 0;
  let active = 0;
  for (const row of Object.values(cellMeta)) {
    for (const meta of Object.values(row)) {
      filled++;
      if (meta.confidence_score >= minConfidence) active++;
    }
  }
  return { filled, active };
}

export function ResultsContent({
  data,
  taskId,
  threshold,
  setThreshold,
}: {
  data: TaskResultResponse;
  taskId: string;
  threshold: number;
  setThreshold: (v: number) => void;
}) {
  const { setStep } = useStep();
  const [rejectOpen, setRejectOpen] = useState(false);
  const [downloadOpen, setDownloadOpen] = useState(false);
  const taskResult = data.result as TaskResult;
  /* `final_response` is the recovery output: preview table + cell_meta, run_stats,
  optional markdown summary, and CSV/Parquet download URLs.
  Typed as RunResult */
  const { final_response: result } = taskResult;
  // a paused run has a gate and no final response, so there is no result
  // to show here
  if (!result) return null;
  const avgConfidence = result?.run_stats?.recovery_stats?.average_confidence;
  const cellMeta = result.preview?.meta.cell_meta ?? {};
  const { filled: filledCount, active: activeCount } = countCells(
    cellMeta,
    threshold
  );

  return (
    <div className='flex flex-col gap-5'>
      {/* Avg confidence */}
      <div className='flex items-center justify-end'>
        {avgConfidence != null && (
          <span className='rounded-full border border-primary/20 bg-primary/10 px-3 py-1 text-xs font-semibold text-brand-accent'>
            Avg. Confidence {Math.round(avgConfidence * 100)}%
          </span>
        )}
      </div>

      {/* Run summary stat cards */}
      {result.run_stats && result.preview && (
        <RunSummary runStats={result.run_stats} cellMeta={cellMeta} />
      )}

      {/* LLM text summary */}
      {result.text_summary_md && (
        <TextSummary markdown={result.text_summary_md} />
      )}

      {/* Source contribution stats */}
      {result.run_stats && result.preview && (
        <SourceStats
          sourceStats={result.run_stats.source_stats}
          cellMeta={cellMeta}
        />
      )}

      {/* Confidence threshold slider */}
      {/* TODO(#546): send the threshold in the gate reply on Accept so the
          graph filters the download; for now it only filters the preview */}
      {result.preview && (
        <ConfidenceThreshold
          value={threshold}
          onChange={setThreshold}
          filledCount={filledCount}
          activeCount={activeCount}
        />
      )}

      {/* Data table */}
      {result.preview && (
        <TableDisplay
          preview={result.preview}
          cellMeta={cellMeta}
          threshold={threshold}
        />
      )}

      {/* Action buttons */}
      <div className='-mt-2 flex flex-col gap-2'>
        <div className='flex items-center justify-between'>
          {/* Reject: opens FeedbackRejectModal (see below) */}
          <Button
            variant='destructive-outline'
            onClick={() => setRejectOpen(true)}
          >
            <X className='size-4' />
            Reject
          </Button>
          {/* Accept & Download: opens DownloadModal (see below) */}
          {/* TODO(#546): send the gate reply (decision, threshold, format)
              via respondToGate() and download the one URL it returns */}
          <Button
            onClick={() => {
              setStep(STEPS.download);
              setDownloadOpen(true);
            }}
          >
            <Download className='size-4' />
            Accept & Download
          </Button>
        </div>
      </div>
      {/* Modal opened by Reject — feedback / rejection flow for this run */}
      {rejectOpen && (
        <FeedbackRejectModal
          open={rejectOpen}
          onOpenChange={setRejectOpen}
          taskId={taskId}
          runId={taskResult.run_id}
          confidenceThreshold={threshold}
        />
      )}
      {/* Modal opened by Accept & Download — CSV / Parquet download */}
      {downloadOpen && (
        <DownloadModal
          open={downloadOpen}
          onOpenChange={(open) => {
            setDownloadOpen(open);
            if (!open) setStep(STEPS.review);
          }}
          csvUrl={result.result_csv_url}
          parquetUrl={result.result_parquet_url}
          runId={taskResult.run_id}
          taskId={taskId}
          confidenceThreshold={threshold}
        />
      )}
    </div>
  );
}
