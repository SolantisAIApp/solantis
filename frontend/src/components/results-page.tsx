'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Check, FlaskConical } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import TaskResultDisplay from '@/components/task-result-display';
import TableDisplay from '@/components/table-display';
import RunSummary from '@/components/run-summary';
import TextSummary from '@/components/text-summary';
import SourceStats from '@/components/source-stats';
import ConfidenceThreshold from '@/components/confidence-threshold';
import { slideUp } from '@/lib/animations/motion-variants';
import { motion } from 'framer-motion';
import type { CellMeta, TaskResult } from '@/lib/types/task-result';

function countCells(
  cellMeta: Record<string, Record<string, CellMeta>>,
  minConfidence: number
): { imputed: number; active: number } {
  let imputed = 0;
  let active = 0;
  for (const row of Object.values(cellMeta)) {
    for (const meta of Object.values(row)) {
      imputed++;
      if (meta.confidence_score >= minConfidence) active++;
    }
  }
  return { imputed, active };
}

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();
  const [threshold, setThreshold] = useState(0);

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-1 flex-col'>
      <TaskResultDisplay taskId={taskId} onReset={() => router.push('/')}>
        {(data) => {
          const { final_response: result } = data.result as TaskResult;
          const avgConfidence =
            result?.run_stats?.imputation_stats?.average_confidence;
          const cellMeta = result.preview?.meta.cell_meta ?? {};
          const { imputed: imputedCount, active: activeCount } = countCells(
            cellMeta,
            threshold
          );

          return (
            <div className='flex flex-col gap-5'>
              {/* Phase pill + avg confidence */}
              <div className='flex items-center justify-between'>
                <TooltipProvider>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span className='flex cursor-help items-center gap-1.5 rounded-full border border-warning/20 bg-warning/10 px-3 py-1 text-xs font-semibold text-warning'>
                        <FlaskConical className='h-3.5 w-3.5' />
                        SAMPLE PREVIEW
                      </span>
                    </TooltipTrigger>
                    <TooltipContent
                      side='right'
                      className='border-warning/30 bg-warning/20 text-warning-foreground'
                    >
                      <p className='font-semibold text-warning'>
                        You are reviewing a sample
                      </p>
                      <p className='mt-0.5 font-normal text-muted-foreground'>
                        This preview prioritizes rows with the most changes.
                      </p>
                    </TooltipContent>
                  </Tooltip>
                </TooltipProvider>
                {avgConfidence != null && (
                  <span className='rounded-full border border-primary/20 bg-primary/10 px-3 py-1 text-xs font-semibold text-primary'>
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
              {result.preview && (
                <ConfidenceThreshold
                  value={threshold}
                  onChange={setThreshold}
                  imputedCount={imputedCount}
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

              {/* Actions */}
              <div className='flex items-center justify-between'>
                <Button
                  variant='destructive-outline'
                  onClick={() => router.push('/')}
                >
                  Start Over
                </Button>
                <Button
                  variant='success'
                  onClick={() => {
                    // TODO: Replace with useMutation to POST /tasks/accept
                    console.log('Accept sample payload:', {
                      task_id: taskId,
                      confidence_threshold: threshold,
                    });
                  }}
                >
                  <Check className='size-4' />
                  Accept & Process Full Dataset
                </Button>
              </div>
            </div>
          );
        }}
      </TaskResultDisplay>
    </motion.div>
  );
};

export default ResultsPage;
