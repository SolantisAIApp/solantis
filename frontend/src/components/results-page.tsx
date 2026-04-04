'use client';

import { useRouter } from 'next/navigation';
import { FlaskConical } from 'lucide-react';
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
import { slideUp } from '@/lib/animations/motion-variants';
import { motion } from 'framer-motion';
import type { TaskResult } from '@/lib/types/task-result';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-1 flex-col'>
      <TaskResultDisplay taskId={taskId} onReset={() => router.push('/')}>
        {(data) => {
          const { final_response: result } = data.result as TaskResult;
          const avgConfidence =
            result?.run_stats?.imputation_stats?.average_confidence;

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
                <RunSummary
                  runStats={result.run_stats}
                  cellMeta={result.preview.meta.cell_meta}
                />
              )}

              {/* LLM text summary */}
              {result.text_summary_md && (
                <TextSummary markdown={result.text_summary_md} />
              )}

              {/* Source contribution stats */}
              {result.run_stats && result.preview && (
                <SourceStats
                  sourceStats={result.run_stats.source_stats}
                  cellMeta={result.preview.meta.cell_meta}
                />
              )}

              {/* Data table */}
              {result.preview && (
                <TableDisplay
                  preview={result.preview}
                  cellMeta={result.preview.meta.cell_meta}
                />
              )}

              {/* Actions */}
              <Button
                onClick={() => router.push('/')}
                variant='outline'
                className='w-full'
              >
                Enrich New Dataset
              </Button>
            </div>
          );
        }}
      </TaskResultDisplay>
    </motion.div>
  );
};

export default ResultsPage;
