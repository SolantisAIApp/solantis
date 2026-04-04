'use client';

import { createContext, useContext, useState } from 'react';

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
