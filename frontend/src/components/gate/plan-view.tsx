'use client';

/*
  PlanView — the user plan shown at the plan approval gate, laid out as
  mockup H: the summary and a guide on top, then the Fill strategy, Data
  understanding and Left empty sections, each opening on a click.
*/

import ReactMarkdown from 'react-markdown';
import { useState } from 'react';
import { Info } from 'lucide-react';
import { ExpandableSection } from '@/components/ui/expandable-section';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import type { UserPlan, UserPlanStep } from '@/lib/types/task-result';
import { formatCount } from '@/lib/utils';

// what the confidence of a step means, shown next to it
const CONFIDENCE_TIP =
  'This is an estimate made while planning, from a look at your data. ' +
  'The confidence of every filled value is measured after the run.';
// what "about" before a count means, shown next to it
const ESTIMATE_TIP =
  'Only part of this could be tested in advance, so the final count may ' +
  'differ.';
// per web limit, its name in the step's line and why it exists, shown next
// to the line
const WEB_LIMITS = {
  web_requests: {
    name: 'web request limit',
    tip: 'I send at most 100 web requests per step, to keep Solantis free.',
  },
  page_reads: {
    name: 'page read limit',
    tip: 'I read at most 12 web pages per step, to keep Solantis free.',
  },
};

// an info icon that shows a short text on hover, focus or tap; a tap keeps
// it open, since a tooltip closes on a click of its trigger, and a tap
// anywhere else closes it
function InfoTip({ text, className }: { text: string; className: string }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <TooltipProvider>
      <Tooltip open={isOpen} onOpenChange={setIsOpen}>
        <TooltipTrigger asChild>
          <Info
            tabIndex={0}
            aria-label={text}
            className={className}
            onClick={(event) => {
              event.preventDefault();
              setIsOpen(true);
            }}
          />
        </TooltipTrigger>
        <TooltipContent className='max-w-60'>{text}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

// steps that run together because they wait for the same earlier steps,
// e.g. {label: 'Then', steps: [step 2, step 3]}
export interface PlanStage {
  label: string;
  steps: UserPlanStep[];
}

/**
 * Group the steps into stages by what they wait for.
 *
 * A step without waits_for_steps is in stage 1; any other step is one
 * stage after the latest step it waits for.
 *
 * @param steps The plan's steps in plan order.
 * @returns The stages in order, labeled '' when there is one stage,
 *   'First' and 'Then' for two, 'First', 'Then' and 'Finally' for three
 *   or more, e.g. [{label: 'First', steps: [...]}, {label: 'Then', ...}].
 */
export function groupStepsIntoStages(steps: UserPlanStep[]): PlanStage[] {
  // step number -> its stage, starting at 1
  const stageByStep = new Map<number, number>();
  for (const step of steps) {
    const earlierStages = step.waits_for_steps.map(
      (stepNumber) => stageByStep.get(stepNumber) ?? 0
    );
    stageByStep.set(step.step_number, Math.max(0, ...earlierStages) + 1);
  }
  const stageCount = Math.max(0, ...stageByStep.values());
  const stages: PlanStage[] = [];
  for (let stage = 1; stage <= stageCount; stage++) {
    const label =
      stageCount === 1
        ? ''
        : stage === 1
          ? 'First'
          : stage === stageCount && stageCount >= 3
            ? 'Finally'
            : 'Then';
    stages.push({
      label,
      steps: steps.filter(
        (step) => stageByStep.get(step.step_number) === stage
      ),
    });
  }
  return stages;
}

// bold numbers and code-style names inside the plan's markdown texts
const inlineMarkdown = {
  p: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
  strong: ({ children }: { children?: React.ReactNode }) => (
    <strong className='font-semibold'>{children}</strong>
  ),
  code: ({ children }: { children?: React.ReactNode }) => (
    <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-[12.5px] text-brand-accent sm:text-[13.5px]'>
      {children}
    </code>
  ),
};

// one plan text, e.g. "I'll fill **2** of the **16** missing values."
export function PlanText({ text }: { text: string }) {
  return <ReactMarkdown components={inlineMarkdown}>{text}</ReactMarkdown>;
}

// a section row of the plan card with its title and an optional count on
// the right; it starts closed
function PlanSection({
  title,
  count,
  children,
}: {
  title: string;
  count?: string;
  children: React.ReactNode;
}) {
  return (
    <ExpandableSection title={title} count={count}>
      <div className='text-[15px] leading-relaxed sm:text-base'>{children}</div>
    </ExpandableSection>
  );
}

// one labeled detail of a step, e.g. Step rule
function StepField({
  label,
  children,
}: {
  label: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className='mt-2.5'>
      <div className='mb-0.5 flex items-center text-[11.5px] font-bold sm:text-[13px] tracking-wider text-muted-foreground uppercase'>
        {label}
      </div>
      <div>{children}</div>
    </div>
  );
}

// one step of the timeline: its number, title and fill count, opening
// into its details
function StepRow({ step }: { step: UserPlanStep }) {
  const valuesFilled = step.columns_filled.reduce(
    (sum, column) => sum + column.filled,
    0
  );
  return (
    <ExpandableSection
      variant='step'
      leading={
        <span className='grid size-[22px] shrink-0 place-items-center rounded-full bg-accent text-xs font-bold text-brand-accent sm:text-[13px]'>
          {step.step_number}
        </span>
      }
      title={<PlanText text={step.step_title} />}
      count={`${formatCount(valuesFilled)} values`}
    >
      <div className='text-[14.5px] sm:text-base'>
        <StepField label='Columns filled'>
          <ul>
            {step.columns_filled.map((column) => {
              // e.g. "all 5 missing values", "4 of 9 missing values", or
              // "about 4 of 9 missing values" when only part of the fill
              // could be tested; an estimate that covers every missing
              // value reads "all" too, with the tooltip
              let countText = `${column.filled} of ${column.missing} missing values`;
              if (column.filled === column.missing) {
                countText = `all ${column.missing} missing values`;
              } else if (column.estimated) {
                countText = `about ${countText}`;
              }
              return (
                <li key={column.column}>
                  <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-[12.5px] break-all text-brand-accent sm:text-[13.5px]'>
                    {column.column}
                  </code>{' '}
                  {countText}
                  {column.estimated && (
                    <InfoTip
                      text={ESTIMATE_TIP}
                      className='ml-1 inline size-3.5 cursor-help align-[-2px] text-muted-foreground'
                    />
                  )}
                  {/* the values a web limit leaves empty, written by code */}
                  {column.over_limit > 0 && column.limit && (
                    <p className='mt-0.5'>
                      {formatCount(column.over_limit)} values will stay empty
                      because of the {WEB_LIMITS[column.limit].name}. See Left
                      empty.
                      <InfoTip
                        text={WEB_LIMITS[column.limit].tip}
                        className='ml-1 inline size-3.5 cursor-help align-[-2px] text-muted-foreground'
                      />
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        </StepField>
        {step.rows_filled && (
          <StepField label='Rows filled'>
            <PlanText text={step.rows_filled} />
          </StepField>
        )}
        <StepField label='Step rule'>
          <PlanText text={step.step_rule} />
        </StepField>
        <StepField label='Step strategy'>
          <PlanText text={step.step_strategy} />
        </StepField>
        {step.waits_for && (
          <StepField label='Waits for'>
            <PlanText text={step.waits_for} />
          </StepField>
        )}
        <StepField
          label={
            <>
              Confidence
              <InfoTip
                text={CONFIDENCE_TIP}
                className='ml-1 size-3.5 cursor-help'
              />
            </>
          }
        >
          I estimate that {Math.round(step.confidence * 100)}% of these values
          will be right.
        </StepField>
      </div>
    </ExpandableSection>
  );
}

// one titled block inside Data understanding
function UnderstandingBlock({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className='border-t py-3 first:border-t-0 first:pt-0'>
      <div className='mb-1 text-[13.5px] font-semibold sm:text-[15px]'>
        {title}
      </div>
      {children}
    </div>
  );
}

export function PlanView({ plan }: { plan: UserPlan }) {
  const stages = groupStepsIntoStages(plan.fill_steps);
  const stepCount = plan.fill_steps.length;
  const valuesLeftEmpty = (plan.left_empty ?? []).reduce(
    (sum, group) => sum + group.count,
    0
  );

  return (
    <div className='flex flex-col'>
      <div className='mb-4 flex flex-col gap-3 text-base leading-7'>
        {plan.summary.map((sentence) => (
          <p key={sentence}>
            <PlanText text={sentence} />
          </p>
        ))}
        <p>
          Open <strong>Fill strategy</strong> to see how each value is filled
          {plan.left_empty ? ', ' : ' and '}
          <strong>Data understanding</strong> to check what I found in your
          files
          {plan.left_empty && (
            <>
              , and <strong>Left empty</strong> to see why some values stay
              empty
            </>
          )}
          .
        </p>
      </div>

      <PlanSection
        title='Fill strategy'
        count={`${stepCount} ${stepCount === 1 ? 'step' : 'steps'}`}
      >
        <div className='mb-3.5 flex flex-col gap-1'>
          {plan.fill_strategy_summary.map((sentence) => (
            <p key={sentence}>
              <PlanText text={sentence} />
            </p>
          ))}
        </div>
        {stages.map((stage, stageIndex) => (
          <div key={stageIndex} className='-mx-2 mt-2 first:mt-0'>
            {(stage.label || stage.steps.length > 1) && (
              <div className='px-2 pb-0.5 text-[11.5px] font-bold sm:text-[13px] tracking-wider text-brand-accent uppercase'>
                {stage.label}
                {stage.steps.length > 1 && (
                  <span className='font-medium tracking-normal text-muted-foreground normal-case'>
                    {stage.label ? ' · ' : ''}
                    {stage.steps.length} steps at the same time
                  </span>
                )}
              </div>
            )}
            {stage.steps.map((step) => (
              <StepRow key={step.step_number} step={step} />
            ))}
          </div>
        ))}
      </PlanSection>

      <PlanSection title='Data understanding'>
        <UnderstandingBlock title='Your target dataset'>
          <PlanText text={plan.target_understanding} />
        </UnderstandingBlock>
        {plan.sources_provided && (
          <UnderstandingBlock title='Sources you provided'>
            <PlanText text={plan.sources_provided} />
          </UnderstandingBlock>
        )}
        <UnderstandingBlock title='Sources used'>
          <div className='flex flex-col gap-1.5'>
            {plan.source_usage.map((source) => (
              <p key={source.source_name}>
                <PlanText text={source.source_usage} />
              </p>
            ))}
          </div>
        </UnderstandingBlock>
        {plan.notes && (
          <UnderstandingBlock title='Notes'>
            <PlanText text={plan.notes} />
          </UnderstandingBlock>
        )}
      </PlanSection>

      {plan.left_empty && (
        <PlanSection
          title='Left empty'
          count={`${formatCount(valuesLeftEmpty)} values`}
        >
          <ul className='flex flex-col'>
            {plan.left_empty.map((group) => (
              <li
                key={group.columns.join(',')}
                className='border-t py-2.5 first:border-t-0 first:pt-0'
              >
                <div className='flex flex-wrap items-center gap-1.5'>
                  {group.columns.map((column) => (
                    <code
                      key={column}
                      className='rounded bg-muted px-1.5 py-0.5 font-mono text-[12.5px] break-all text-brand-accent sm:text-[13.5px]'
                    >
                      {column}
                    </code>
                  ))}
                  <span className='text-muted-foreground'>
                    · {group.count} values
                  </span>
                </div>
                <PlanText text={group.explanation} />
              </li>
            ))}
          </ul>
        </PlanSection>
      )}

      {plan.wording_may_be_off && (
        <p className='mt-1 text-xs text-muted-foreground sm:text-[13px]'>
          Part of the wording of this plan may be off. The steps, columns and
          counts are exact.
        </p>
      )}
    </div>
  );
}
