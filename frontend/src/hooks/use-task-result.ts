import { useQuery } from '@tanstack/react-query';
import { TaskResultResponse } from '@/lib/types/task-result';

const POLL_INTERVAL = 500; // 500ms
const POLL_TIMEOUT = 20 * 60 * 1000; // 20 minutes

export const useTaskResult = (taskId: string | null) => {
  return useQuery<TaskResultResponse>({
    queryKey: ['taskResult', taskId],
    queryFn: async () => {
      const response = await fetch(
        `http://localhost:8000/tasks/result/${taskId}`,
        { credentials: 'include' }
      );
      if (!response.ok) {
        throw new Error('Failed to fetch result');
      }
      return response.json();
    },
    enabled: !!taskId,
    // this function defines poll interval based on the task status
    // polls as long as no task result is available yet in intervals of 500ms
    refetchInterval: (query) => {
      const data = query.state.data;

      // Check timeout
      const startTime = query.state.dataUpdatedAt || Date.now();
      const elapsed = Date.now() - startTime;
      if (elapsed > POLL_TIMEOUT) {
        return false; // Stop polling after timeout of 20 minutes
      } // TODO: Decrease timeout once graph is more performant

      // Stop polling if terminal state (SUCCESS or FAILURE)
      // If there is no result data yet, keep polling
      if (!data) return POLL_INTERVAL;
      const status = data.state;
      // Stop polling if terminal state value for status field in api response
      // is SUCCESS or FAILURE
      return status === 'SUCCESS' || status === 'FAILURE'
        ? false
        : POLL_INTERVAL;
    },
    placeholderData: (previousData) => previousData,
    retry: false,
    refetchOnWindowFocus: false,
    notifyOnChangeProps: ['data', 'error'],
  });
};
