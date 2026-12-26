'use client';

/*
  ResultsContent — the result page rendered by TaskRunShell on SUCCESS:
  one card with the numbers, the Summary and Fill sources rows, the
  confidence slider and row filter, and the preview table. The solid
  bar at the bottom holds Reject and "Accept and download". Once the file
  is saved, the download page takes the result's place.
*/

import { useRef, useState } from 'react';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { GlowCard } from '@/components/ui/glow-card';
import { FloatingActions, PageFrame } from '@/components/ui/page-frame';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import TableDisplay from '@/components/table-display';
import RunSummary from '@/components/run-summary';
import TextSummary from '@/components/text-summary';
import SourceStats from '@/components/source-stats';
import ConfidenceThreshold from '@/components/confidence-threshold';
import FeedbackModal from '@/components/feedback-modal';
import DownloadModal, {
  type DownloadedFile,
} from '@/components/download-modal';
import { DownloadPage } from '@/components/download-page';
import type {
  CellMeta,
  TaskResult,
  TaskResultResponse,
} from '@/lib/types/task-result';
import { track } from '@/lib/analytics/track';
import { formatCount } from '@/lib/utils';

function countCells(
  cellMeta: Record<string, Record<string, CellMeta>>,
  minConfidence: number
): { filled: number; active: number; highest: number } {
  let filled = 0;
  let active = 0;
  let highest = 0;
  for (const row of Object.values(cellMeta)) {
    for (const meta of Object.values(row)) {
      filled++;
      if (meta.confidence_score >= minConfidence) active++;
      highest = Math.max(highest, meta.confidence_score);
    }
  }
  return { filled, active, highest };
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
  // whether the tooltip says why the download is off
  const [isReasonOpen, setIsReasonOpen] = useState(false);
  const [downloadedFile, setDownloadedFile] = useState<DownloadedFile | null>(
    null
  );
  // the first opened source counts once per run, not once per value
  const sourceOpened = useRef(false);
  const taskResult = data.result as TaskResult;
  /* `final_response` is the recovery output: preview table + cell_meta, run_stats,
  optional markdown summary, and CSV/Parquet download URLs.
  Typed as RunResult */
  const { final_response: result } = taskResult;
  // a paused run has a gate and no final response, so there is no result
  // to show here
  if (!result) return null;
  const cellMeta = result.preview?.meta.cell_meta ?? {};
  const {
    filled: filledCount,
    active: activeCount,
    highest: highestInPreview,
  } = countCells(cellMeta, threshold);
  const totalFilled =
    result.run_stats?.recovery_stats.recovered_cells_count ?? filledCount;

  if (downloadedFile) {
    return (
      <DownloadPage
        file={downloadedFile}
        taskId={taskId}
        runId={taskResult.run_id}
        confidenceThreshold={threshold}
      />
    );
  }

  // the preview can miss the values with the highest confidence, so it
  // counts only when it holds every filled value of the dataset
  const highestConfidence =
    result.run_stats?.recovery_stats.highest_confidence ??
    (filledCount === totalFilled ? highestInPreview : undefined);
  const nothingKept =
    totalFilled > 0 &&
    highestConfidence !== undefined &&
    threshold > highestConfidence;

  // the page has only the preview rows, so the note counts those
  let keptNote: string | undefined;
  if (nothingKept) {
    keptNote = `No filled value reaches ${Math.round(threshold * 100)}% confidence`;
  } else if (result.preview) {
    keptNote = `${formatCount(activeCount)} of ${formatCount(filledCount)} filled values kept in the preview`;
  }

  return (
    <PageFrame
      position='top'
      title='Your filled dataset'
      description='Check the values, keep the ones you trust, then download.'
    >
      <GlowCard className='mt-6'>
        {result.run_stats && result.preview && (
          <RunSummary runStats={result.run_stats} cellMeta={cellMeta} />
        )}
        <div className='mt-5'>
          <AnalyticsMask>
            {result.text_summary_md && (
              <TextSummary markdown={result.text_summary_md} />
            )}
            {result.run_stats && result.preview && (
              <SourceStats
                sourceStats={result.run_stats.source_stats}
                cellMeta={cellMeta}
              />
            )}
          </AnalyticsMask>
        </div>
        {result.preview && (
          <TableDisplay
            preview={result.preview}
            cellMeta={cellMeta}
            threshold={threshold}
            onSourceOpened={() => {
              if (sourceOpened.current) return;
              sourceOpened.current = true;
              track('Fill Source Opened', { run_id: taskResult.run_id });
            }}
            toolbarStart={
              <ConfidenceThreshold
                value={threshold}
                onChange={setThreshold}
                filledCount={filledCount}
                activeCount={activeCount}
              />
            }
          />
        )}
      </GlowCard>

      <FloatingActions bar note={keptNote}>
        <Button
          variant='outline'
          size='lg'
          className='text-[15px]'
          onClick={() => {
            track('Reject Opened', { run_id: taskResult.run_id });
            setRejectOpen(true);
          }}
        >
          Reject
        </Button>
        {nothingKept ? (
          <TooltipProvider>
            <Tooltip open={isReasonOpen} onOpenChange={setIsReasonOpen}>
              {/* a disabled button gets no pointer events, so the tooltip
                  listens on a wrapper around it; a tap opens it on a phone */}
              <TooltipTrigger asChild>
                <span
                  tabIndex={0}
                  className='inline-flex cursor-pointer rounded-lg'
                  onClick={(event) => {
                    event.preventDefault();
                    setIsReasonOpen(true);
                  }}
                >
                  <Button size='lg' className='w-full text-[15px]' disabled>
                    Accept and download
                  </Button>
                </span>
              </TooltipTrigger>
              <TooltipContent className='max-w-60'>
                {keptNote}. Move the slider to{' '}
                {/* rounded first, since 0.57 * 100 is just below 57 */}
                {Math.floor(Math.round(highestConfidence * 1000) / 10)}% or
                lower to download.
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        ) : (
          <Button
            size='lg'
            className='text-[15px]'
            onClick={() => {
              track('Download Opened', { run_id: taskResult.run_id });
              setStep(STEPS.download);
              setDownloadOpen(true);
            }}
          >
            Accept and download
          </Button>
        )}
      </FloatingActions>

      {rejectOpen && (
        <FeedbackModal
          kind='reject'
          open={rejectOpen}
          onOpenChange={setRejectOpen}
          taskId={taskId}
          runId={taskResult.run_id}
          confidenceThreshold={threshold}
        />
      )}
      {downloadOpen && (
        <DownloadModal
          open={downloadOpen}
          onOpenChange={(open) => {
            setDownloadOpen(open);
            if (!open) setStep(STEPS.review);
          }}
          onDownloaded={(file) => {
            setDownloadOpen(false);
            setDownloadedFile(file);
          }}
          runId={taskResult.run_id}
          taskId={taskId}
          confidenceThreshold={threshold}
          totalFilled={totalFilled}
        />
      )}
    </PageFrame>
  );
}
