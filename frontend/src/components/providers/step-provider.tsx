'use client';

import { createContext, useContext, useState } from 'react';

// the navbar steps of a run, in order
export const STEP_LABELS = [
  'Upload',
  'Planning',
  'Plan review',
  'Processing',
  'Result review',
  'Download',
];

// each navbar step's position in STEP_LABELS
export const STEPS = {
  upload: 0,
  planning: 1,
  planReview: 2,
  processing: 3,
  review: 4,
  download: 5,
};

interface StepContextValue {
  step: number;
  setStep: (step: number) => void;
}

const StepContext = createContext<StepContextValue | null>(null);

export function StepProvider({ children }: { children: React.ReactNode }) {
  const [step, setStep] = useState(0);

  return <StepContext value={{ step, setStep }}>{children}</StepContext>;
}

export function useStep() {
  const context = useContext(StepContext);
  if (!context) {
    throw new Error('useStep must be used within a StepProvider');
  }
  return context;
}
