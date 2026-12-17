export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
export const WS_BASE_URL: string = import.meta.env.VITE_WS_BASE_URL ?? 'ws://localhost:8000'
/** The seeded demo accounts on the login page: only on a developer's machine, unless a demo site asks for them. */
const demo = import.meta.env.VITE_SHOW_DEMO_ACCOUNTS as string | undefined
export const SHOW_DEMO_ACCOUNTS: boolean = demo !== undefined ? demo === 'true' : import.meta.env.DEV
