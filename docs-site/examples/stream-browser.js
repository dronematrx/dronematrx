// Browsers cannot set headers on a WebSocket, so the key is sent as the first message.
// The page's origin must be listed in CORS_ORIGINS for REST calls. Use a key with the role
// OBSERVER: everyone who can open the page can read the key.
export function follow(baseUrl, apiKey, onMessage) {
  const ws = new WebSocket(`${baseUrl.replace('http', 'ws')}/api/v1/stream`)
  const send = (message) => ws.send(JSON.stringify(message))
  ws.onopen = () => send({ action: 'auth', api_key: apiKey })
  ws.onmessage = ({ data }) => {
    const message = JSON.parse(data)
    if (message.type === 'welcome') send({ action: 'subscribe', channels: ['telemetry', 'events'] })
    else if (message.type === 'ping') send({ action: 'pong' })
    else onMessage(message)
  }
  return ws // ws.close() ends it; listen to 'close' to reconnect
}
