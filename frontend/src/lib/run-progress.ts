// Reads a run's events and works out what the waiting page should show.

import type {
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
  // true while the translator node turns the finished plan into the plan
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
      subtitle: null,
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

// the newest status of every step, [] before the first step starts
export function readStepProgress(events: RunEvent[]): StepProgress[] {
  const lastStatuses = events.findLast(
    (event) => event.type === 'step_statuses'
  );
  return lastStatuses?.type === 'step_statuses' ? lastStatuses.data.steps : [];
}
