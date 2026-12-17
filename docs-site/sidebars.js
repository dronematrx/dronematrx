/** @type {import('@docusaurus/plugin-content-docs').SidebarsConfig} */
export default {
  developer: [
    'developer/getting-started',
    'developer/architecture',
    {
      type: 'category', label: 'API reference', link: { type: 'doc', id: 'developer/api/index' },
      items: [
        'developer/api/missions', 'developer/api/fleet', 'developer/api/drones', 'developer/api/detections', 'developer/api/reports', 'developer/api/api-keys',
        'developer/api/schemas',
      ],
    },
    'developer/websocket',
    'developer/deployment',
    'developer/contributing',
  ],
  handbook: [
    'handbook/introduction', 'handbook/mission-planning', 'handbook/simulation', 'handbook/live-operations', 'handbook/replay', 'handbook/reports',
    'handbook/settings', 'handbook/troubleshooting',
  ],
}
