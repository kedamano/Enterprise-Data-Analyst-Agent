/** Subscribe to a server-sent JSON stream; returns null when EventSource is unavailable. */
export function subscribeJson<T>(
  url: string,
  onMessage: (data: T) => void,
  onError?: () => void,
): (() => void) | null {
  if (typeof EventSource === "undefined") return null;
  const es = new EventSource(url);
  es.onmessage = (event) => {
    try {
      onMessage(JSON.parse(event.data) as T);
    } catch {
      /* ignore malformed frame */
    }
  };
  es.onerror = () => {
    onError?.();
  };
  return () => es.close();
}
