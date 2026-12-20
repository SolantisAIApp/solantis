// Reads a run's events and works out what the waiting page should show.

import type {
  DatasetPreview,
  PlanDraft,
  RunEvent,
  StepProgress,
} from '@/lib/types/task-result';

export interface PlanningProgress {
  title: string;
  // the grey line under the title; only a plan written again has one, the
  // line under "Refining your plan"; null otherwise
  subtitle: string | null;
  // what the planner has been doing, oldest first
  activityLines: string[];
  // the plan as far as it is written, null before writing starts
  planDraft: PlanDraft | null;
  // true while the plan_translator node turns the finished plan into the plan
  // the user reviews
  isPreparingReview: boolean;
}

const REFINING_SUBTITLE =
  'A few quick corrections so it meets our quality standards.';

function findLastPlanDraftIndex(events: RunEvent[]): number {
  return events.findLastIndex((event) => event.type === 'plan_draft');
}

// tool calls in a row that read the same show as one line
function readActivityLines(events: RunEvent[]): string[] {
  const lines: string[] = [];
  for (const event of events) {
    if (event.type === 'planner_activity' && event.data.text !== lines.at(-1)) {
      lines.push(event.data.text);
    }
  }
  return lines;
}

// tool calls after the plan was written mean the planner is re-checking it
export function readPlanningProgress(events: RunEvent[]): PlanningProgress {
  const lastDraftIndex = findLastPlanDraftIndex(events);
  const lastDraftEvent = events[lastDraftIndex];
  const planDraft =
    lastDraftEvent?.type === 'plan_draft' ? lastDraftEvent.data : null;
  if (events.some((event) => event.type === 'plan_translating')) {
    return {
      title: 'Writing your plan',
      subtitle: null,
      activityLines: [],
      planDraft,
      isPreparingReview: true,
    };
  }
  if (planDraft === null) {
    return {
      title: 'Getting to know your data',
      subtitle:
        'Solantis checks your files and works out how to fill each column.',
      activityLines: readActivityLines(events),
      planDraft: null,
      isPreparingReview: false,
    };
  }
  const linesAfterDraft = readActivityLines(events.slice(lastDraftIndex + 1));
  if (linesAfterDraft.length > 0) {
    return {
      title: 'Checking your plan',
      subtitle: null,
      activityLines: linesAfterDraft,
      planDraft: null,
      isPreparingReview: false,
    };
  }
  // a second attempt writes the whole plan again after its checks failed
  const isRefining = planDraft.attempt > 1;
  return {
    title: isRefining ? 'Refining your plan' : 'Writing your plan',
    subtitle: isRefining ? REFINING_SUBTITLE : null,
    activityLines: [],
    planDraft,
    isPreparingReview: false,
  };
}

export interface ExecutionProgress {
  // every step with its newest status and counts
  steps: StepProgress[];
  // the steps that finished in the newest status update; they show on
  // their own until the next update folds them into the total
  justFinishedNumbers: number[];
  // the preview rows as filled now, null before the first preview arrives
  preview: DatasetPreview | null;
  // the preview sent before any step ran, telling which cells were empty
  firstPreview: DatasetPreview | null;
  // the preview before the newest, so only newly filled cells fade in
  previousPreview: DatasetPreview | null;
}

function isFinished(step: StepProgress): boolean {
  return step.status === 'completed' || step.status === 'failed';
}

export function readExecutionProgress(events: RunEvent[]): ExecutionProgress {
  const statusUpdates = events.flatMap((event) =>
    event.type === 'step_statuses' ? [event.data.steps] : []
  );
  const previews = events.flatMap((event) =>
    event.type === 'dataset_preview' ? [event.data] : []
  );
  const steps = statusUpdates.at(-1) ?? [];
  const earlierSteps = statusUpdates.at(-2) ?? [];
  const finishedEarlier = new Set(
    earlierSteps.filter(isFinished).map((step) => step.step_number)
  );
  return {
    steps,
    justFinishedNumbers: steps
      .filter(
        (step) => isFinished(step) && !finishedEarlier.has(step.step_number)
      )
      .map((step) => step.step_number),
    preview: previews.at(-1) ?? null,
    firstPreview: previews.at(0) ?? null,
    previousPreview: previews.at(-2) ?? null,
  };
}
