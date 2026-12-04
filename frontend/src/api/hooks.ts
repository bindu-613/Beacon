import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import type { IncidentFilters, IncidentInput, InsightKind, NoteInput } from './types';

export const queryKeys = {
  health: ['health'] as const,
  stats: ['incidents', 'stats'] as const,
  incidents: (filters: IncidentFilters) => ['incidents', 'list', filters] as const,
  incident: (id: string) => ['incidents', 'detail', id] as const,
  insights: (id: string) => ['incidents', 'insights', id] as const,
};

export function useHealth() {
  return useQuery({ queryKey: queryKeys.health, queryFn: () => api.health(), staleTime: 5 * 60_000 });
}

export function useStats() {
  return useQuery({ queryKey: queryKeys.stats, queryFn: () => api.stats() });
}

export function useIncidents(filters: IncidentFilters) {
  return useQuery({
    queryKey: queryKeys.incidents(filters),
    queryFn: () => api.listIncidents(filters),
    placeholderData: (previous) => previous,
  });
}

export function useIncident(id: string | undefined) {
  return useQuery({
    queryKey: queryKeys.incident(id ?? 'unknown'),
    queryFn: () => api.getIncident(id as string),
    enabled: Boolean(id),
  });
}

export function useCreateIncident() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: IncidentInput) => api.createIncident(input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['incidents'] });
    },
  });
}

export function useUpdateIncident(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (patch: Partial<IncidentInput>) => api.updateIncident(id, patch),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.incident(id) });
      void queryClient.invalidateQueries({ queryKey: ['incidents', 'list'] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.stats });
    },
  });
}

export function useAddNote(incidentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: NoteInput) => api.createNote(incidentId, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.incident(incidentId) });
    },
  });
}

export function useInsights(incidentId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.insights(incidentId ?? 'unknown'),
    queryFn: () => api.listInsights(incidentId as string),
    enabled: Boolean(incidentId),
    // Poll only while a generation is running, so a pending panel fills itself in.
    refetchInterval: (query) =>
      query.state.data?.some((insight) => insight.status === 'pending') ? 3_000 : false,
  });
}

export function useGenerateInsight(incidentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (kind: InsightKind) => api.generateInsight(incidentId, kind),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.insights(incidentId) });
    },
  });
}

export function useDeleteInsight(incidentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (insightId: string) => api.deleteInsight(incidentId, insightId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.insights(incidentId) });
    },
  });
}
