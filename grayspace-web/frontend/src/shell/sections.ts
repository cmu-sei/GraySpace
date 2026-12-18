/** A deployment's views: the operate ones need a live base; Build (Configuration once live) and Jobs don't. */
export const OPERATE_TABS = [
  { key: 'overview', label: 'Overview' },
  { key: 'map', label: 'Map' },
  { key: 'enclaves', label: 'Enclaves' },
] as const;

/** One menu in the header for the core's services: another service is another row here. */
export const CORE_SERVICES = {
  label: 'Core Services',
  sections: [
    { key: 'dns', label: 'DNS' },
    { key: 'certificates', label: 'Certificate Authorities' },
  ],
} as const;

export const OPERATE_SECTIONS = [...OPERATE_TABS, ...CORE_SERVICES.sections] as const;

export type Section = (typeof OPERATE_SECTIONS)[number]['key'] | 'build' | 'jobs' | 'settings';

export const SECTIONS: Section[] = [...OPERATE_SECTIONS.map((s) => s.key), 'build', 'jobs', 'settings'];

export const isOperateSection = (section: string | undefined): boolean => OPERATE_SECTIONS.some((s) => s.key === section);

/** Where opening a deployment lands: its overview when it is live, else the builder. */
export const landing = (live: boolean): Section => (live ? 'overview' : 'build');
