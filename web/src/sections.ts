export type IconName = 'activity' | 'inbox' | 'folder' | 'monitor' | 'config' | 'play' | 'pause' | 'step' | 'stop' | 'alert' | 'flag' | 'edit' | 'person' | 'chip' | 'file' | 'context' | 'tool' | 'layers' | 'clock' | 'next' | 'plus' | 'upload' | 'download' | 'trash' | 'save' | 'search' | 'database' | 'chat' | 'reset' | 'image' | 'library' | 'send' | 'leave' | 'board' | 'worker' | 'lead' | 'lock' | 'unlock';

export interface Section {
  path: string;
  label: string;
  icon: IconName;
}

export const sections: Section[] = [
  { path: '/', label: 'Chat', icon: 'chat' },
  { path: '/work', label: 'Work', icon: 'activity' },
  { path: '/events', label: 'Events', icon: 'board' },
  { path: '/config', label: 'Config', icon: 'config' },
  { path: '/library', label: 'Library', icon: 'library' },
];

export function sectionFor(path: string): Section {
  return sections.find((s) => s.path !== '/' && path.startsWith(s.path)) ?? (sections[0] as Section);
}
