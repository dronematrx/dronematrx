export const errText = (e: unknown, fallback = 'Request failed') => (e instanceof Error ? e.message : fallback)
