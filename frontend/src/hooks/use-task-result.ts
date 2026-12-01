import { useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getDeviceHeader } from '@/lib/cookies';
import {
  RunEvent,
  TaskResultResponse,
  taskResultSchema,
} from '@/lib/types/task-result';

const POLL_INTERVAL = 500; // 500ms

export const useTaskResult = (taskId: string | null) => {
  // the run events already received for the polled task, so each poll
  // asks only for the newer ones
  const received = useRef<{ taskId: string | null; events: RunEvent[] }>({
    taskId: null,
    events: [],
  });
  return useQuery<TaskResultResponse>({
    queryKey: ['taskResult', taskId],
    queryFn: async () => {
      // a new task, e.g. the one that continues the run after Approve,
      // starts with no events, so its first poll gets all of the run's events
      if (received.current.taskId !== taskId) {
        received.current = { taskId, events: [] };
      }
      // asks for the run's events from start_index on, skipping the ones
      // already received; the cookie proves the caller started the run, the
      // device header when the browser blocks the cookie cross-site
      const startIndex = received.current.events.length;
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/tasks/result/${taskId}?start_index=${startIndex}`,
        { credentials: 'include', headers: { ...getDeviceHeader() } }
      );
      if (!response.ok) {
        throw new Error('Failed to fetch result');
      }
      // the answer holds only the events new since the last poll; they are
      // added after the ones already received
      const newBody: TaskResultResponse = await response.json();
      received.current.events = [
        ...received.current.events,
        ...(newBody.events ?? []),
      ];
      // the page gets every event received so far, not only the new ones,
      // since it works out all it shows, e.g. every activity line so far,
      // from the full list
      const body = { ...newBody, events: received.current.events };
      if (body.state !== 'SUCCESS') return body;
      // a result the pages can't render shows the error view; the console
      // names the fields that broke the check
      const parsed = taskResultSchema.safeParse(body.result);
      if (!parsed.success) {
        console.error('Invalid task result', parsed.error.issues);
        throw new Error('Invalid task result');
      }
      return { ...body, result: parsed.data };
    },
    enabled: !!taskId,
    // polls every 500ms until a terminal state is reached
    refetchInterval: (query) => {
      const data = query.state.data;

      // no data yet, keep polling
      if (!data) return POLL_INTERVAL;

      // stop polling on terminal state
      return data.state === 'SUCCESS' ||
        data.state === 'FAILURE' ||
        data.state === 'REVOKED'
        ? false
        : POLL_INTERVAL;
    },
    placeholderData: (previousData) => previousData,
    retry: false,
    refetchOnWindowFocus: false,
    notifyOnChangeProps: ['data', 'error'],
  });
};
