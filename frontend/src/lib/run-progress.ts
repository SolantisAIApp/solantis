// Reads a run's events and works out what the waiting page should show.

import type {
  PlanDraft,
  RunEvent,
  StepProgress,
} from '@/lib/types/task-result';

export interface PlanningProgress {
  title: string;
  // what the planner has been doing, oldest first
  activityLines: string[];
  // the plan as far as it is written, null before writing starts
  planDraft: PlanDraft | null;
}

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
      title: 'Putting your plan in plain words',
      activityLines: [],
      planDraft,
    };
  }
  if (planDraft === null) {
    return {
      title: 'Getting to know your data',
      activityLines: readActivityLines(events),
      planDraft: null,
    };
  }
  const linesAfterDraft = readActivityLines(events.slice(lastDraftIndex + 1));
  if (linesAfterDraft.length > 0) {
    return {
      title: 'Checking your plan',
      activityLines: linesAfterDraft,
      planDraft: null,
    };
  }
  return {
    title:
      planDraft.attempt > 1
        ? 'Solantis is improving your plan'
        : 'Solantis is writing your plan',
    activityLines: [],
    planDraft,
  };
}

// the newest status of every step, [] before the first step starts
export function readStepProgress(events: RunEvent[]): StepProgress[] {
  const lastStatuses = events.findLast(
    (event) => event.type === 'step_statuses'
  );
  return lastStatuses?.type === 'step_statuses' ? lastStatuses.data.steps : [];
}
