// The stage of a run's task in the address of its page, as ?stage=. It tells
// the page what to show before the API has answered.

const RUN_STAGES = [
  // the task is still running
  'planning',
  'processing',
  // the task ended, on the plan to review or on the result
  'plan_review',
  'result',
] as const;

export type RunStage = (typeof RUN_STAGES)[number];

/**
 * Read the stage from the page's address.
 *
 * @param value The value of ?stage=, if there is one.
 * @returns The stage; a missing or unknown one means processing.
 */
export function readRunStage(value: string | string[] | undefined): RunStage {
  const stage = RUN_STAGES.find((known) => known === value) ?? 'processing';
  return stage;
}
