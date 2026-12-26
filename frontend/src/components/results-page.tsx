'use client';

/*
  ResultsPage — polls the run's task and shows the review page.

  TaskRunShell polls the task from the route /results/{task_id} and shows
  ProcessingView while the run is going. On success this page shows
  GatePage for a plan gate, where Approve sends the reply and opens the
  next task, or ResultsContent for a final response. The confidence
  threshold lives here so the slider value survives the shell
  re-rendering on each poll.
*/

import { useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation } from '@tanstack/react-query';
import TaskRunShell from '@/components/task-run-shell';
import { ResultsContent } from '@/components/results-content';
import { GatePage } from '@/components/gate/gate-page';
import { ProcessingView } from '@/components/processing-view';
import { ErrorCard } from '@/components/ui/error-card';
import { PageFrame } from '@/components/ui/page-frame';
import { GateReplyError, respondToGate } from '@/lib/api/respond-to-gate';
import type { RunStage } from '@/lib/run-stage';
import type { GateReply } from '@/lib/types/task-result';
import { track } from '@/lib/analytics/track';

interface ResultsPageProps {
  taskId: string;
  stage: RunStage;
}

const ResultsPage = ({ taskId, stage }: ResultsPageProps) => {
  const router = useRouter();
  // confidence threshold (0-1) set with the slider on the review page
  const [threshold, setThreshold] = useState(0);
  // false when the page opens; set on the first Approve click before the
  // screen updates, so a fast second click sends nothing
  const replySending = useRef(false);
  // sends the user's reply to the gate
  const replyMutation = useMutation<string, GateReplyError, GateReply>({
    mutationFn: respondToGate,
    // open the processing view of the task that runs the plan; replace,
    // so the back button can't return to the answered plan
    onSuccess: (newTaskId, reply) => {
      track('Plan Approved', { run_id: reply.run_id });
      router.replace(`/results/${newTaskId}?stage=processing`);
    },
    // the plan shows again with the reason, and Approve works again
    onError: (error, reply) => {
      track('Plan Approval Failed', {
        run_id: reply.run_id,
        kind: error.kind,
      });
      replySending.current = false;
    },
  });
  // true from a sent reply until the new task's page opens, so the
  // answered plan is not shown again; while the reply is still sending the
  // plan stays, so a failed reply only adds its error
  const replied = replyMutation.isSuccess;

  return (
    <>
      {replied ? (
        <ProcessingView stage='processing' />
      ) : (
        <TaskRunShell taskId={taskId} stage={stage}>
          {(data) => {
            const gate = data.result?.gate;
            // the backend response shape decides the page: GatePage for a
            // gate, ResultsContent for a final response
            if (!data.result || !gate) {
              // a final response shows the filled data, the confidence
              // slider and the downloads; a run error was already shown by
              // the run shell
              // TODO: a "nothing to fill" final response shows its left-empty
              // reasons in the run gone layout with one "Start a new run"
              // button, never the results page or an Approve button
              return (
                <ResultsContent
                  data={data}
                  taskId={taskId}
                  threshold={threshold}
                  setThreshold={setThreshold}
                />
              );
            }
            // planning_question and result_review gates have no page yet
            if (gate.gate_kind !== 'plan_approval') {
              return (
                <PageFrame title='This run needs a reply the page cannot give yet'>
                  <ErrorCard
                    className='mt-6'
                    heading={`Gate kind ${gate.gate_kind} is not implemented yet`}
                  />
                </PageFrame>
              );
            }
            const runId = data.result.run_id;
            // a plan approval gate shows the plan page with Approve
            return (
              <GatePage
                gate={gate}
                replyError={replyMutation.error?.kind ?? null}
                sending={replyMutation.isPending}
                onReply={(values) => {
                  if (replySending.current) return;
                  replySending.current = true;
                  // send the answers; while it sends Approve is disabled, on
                  // success the new task opens, on failure the plan shows
                  // again with the reason
                  replyMutation.mutate({
                    run_id: runId,
                    interrupt_id: gate.interrupt_id,
                    values,
                  });
                }}
              />
            );
          }}
        </TaskRunShell>
      )}
    </>
  );
};

export default ResultsPage;
