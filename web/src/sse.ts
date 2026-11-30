import type { AguiEvent } from './types';

/**
 * Turns a text/event-stream into events. Feed it chunks as they arrive; a chunk may
 * end in the middle of an event, so the unfinished tail waits in the buffer.
 */
export function createSseParser(onEvent: (event: AguiEvent) => void) {
  let buffer = '';
  return (chunk: string) => {
    buffer += chunk;
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? '';
    for (const block of blocks) {
      const data = block
        .split(/\r?\n/)
        .filter((line) => line.startsWith('data:'))
        .map((line) => line.slice(5).trimStart())
        .join('\n');
      if (data) onEvent(JSON.parse(data) as AguiEvent);
    }
  };
}
