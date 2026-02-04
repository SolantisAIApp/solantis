import { useQuery } from '@tanstack/react-query';
import { TaskResultResponse } from '@/lib/types/task-result';

const POLL_INTERVAL = 500; // 500ms

export const useTaskResult = (taskId: string | null) => {
  return useQuery<TaskResultResponse>({
    queryKey: ['taskResult', taskId],
    queryFn: async () => {
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/tasks/result/${taskId}`,
        { credentials: 'include' }
      );
      if (!response.ok) {
        throw new Error('Failed to fetch result');
      }
      return response.json();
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
