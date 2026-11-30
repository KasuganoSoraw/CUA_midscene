import { setTimeout as sleep } from 'node:timers/promises';
import {
  getMidsceneLocationSchema,
  z,
  type DeviceAction,
  type LocateResultElement,
} from '@midscene/core';

export type KeyboardTypeMode = 'replace' | 'append' | 'typeOnly' | 'clear';

export interface KeyboardTypeTextParam {
  value: string;
  locate?: LocateResultElement;
  mode?: KeyboardTypeMode;
  keyDelayMs?: number;
}

type PressKey = (keyName: string, target?: LocateResultElement) => Promise<void>;
type ReplaceText = (value: string, target: LocateResultElement) => Promise<void>;

export interface ChineseInputRetryOptions {
  isReplay?: () => boolean;
  abortSignal?: AbortSignal;
}

export interface KeyboardTypeTextActionBundle {
  action: DeviceAction<KeyboardTypeTextParam, void>;
  setPressKey: (pressKey: PressKey) => void;
  setReplaceText: (replaceText: ReplaceText) => void;
}

class UnsupportedKeyboardCharacterError extends Error {}

const DEFAULT_KEY_DELAY_MS = 50;

const keyboardTypeTextParamSchema = z.object({
  value: z
    .union([z.string(), z.number()])
    .transform((value) => String(value))
    .describe('The ASCII text to input without using clipboard paste.'),
  locate: getMidsceneLocationSchema()
    .describe('The position of the target input field. If there is no content, locate the center of the input field.')
    .optional(),
  mode: z.enum(['replace', 'clear', 'typeOnly', 'append']).default('replace'),
  keyDelayMs: z.number().optional(),
});

const shiftedSymbols: Record<string, string> = {
  '~': '`',
  '!': '1',
  '@': '2',
  '#': '3',
  $: '4',
  '%': '5',
  '^': '6',
  '&': '7',
  '*': '8',
  '(': '9',
  ')': '0',
  _: '-',
  '+': '=',
  '{': '[',
  '}': ']',
  '|': '\\',
  ':': ';',
  '"': "'",
  '<': ',',
  '>': '.',
  '?': '/',
};

const plainSymbols = new Set(['`', '-', '=', '[', ']', '\\', ';', "'", ',', '.', '/']);

function charCodePoint(char: string): string {
  return `U+${char.codePointAt(0)?.toString(16).toUpperCase().padStart(4, '0') ?? 'UNKNOWN'}`;
}

export function textToKeyboardSequence(value: string): string[] {
  const keys: string[] = [];

  for (const char of value) {
    if (/^[a-z0-9]$/.test(char)) {
      keys.push(char);
      continue;
    }

    if (/^[A-Z]$/.test(char)) {
      keys.push(`Shift+${char}`);
      continue;
    }

    if (char === ' ') {
      keys.push('Space');
      continue;
    }

    if (plainSymbols.has(char)) {
      keys.push(char);
      continue;
    }

    const shiftedBase = shiftedSymbols[char];
    if (shiftedBase) {
      keys.push(`Shift+${shiftedBase}`);
      continue;
    }

    throw new UnsupportedKeyboardCharacterError(
      `KeyboardTypeText 不支持字符 "${char}" (${charCodePoint(char)})，仅支持 ASCII 键盘输入`,
    );
  }

  return keys;
}

function throwIfCancelled(signal?: AbortSignal): void {
  if (signal?.aborted) throw new Error('电脑操作已取消');
}

async function delay(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) return;
  try {
    await sleep(ms, undefined, { signal });
  } catch (error) {
    throwIfCancelled(signal);
    throw error;
  }
}

async function pressWithDelay(
  pressKey: PressKey,
  keyName: string,
  keyDelayMs: number,
  signal?: AbortSignal,
  target?: LocateResultElement,
): Promise<void> {
  throwIfCancelled(signal);
  try {
    await pressKey(keyName, target);
  } finally {
    throwIfCancelled(signal);
  }
  await delay(keyDelayMs, signal);
}

async function tryChineseInputRetry(
  param: KeyboardTypeTextParam, options?: ChineseInputRetryOptions, replaceText?: ReplaceText,
): Promise<boolean> {
  if (!options?.isReplay?.() || !replaceText || !param.locate || (param.mode ?? 'replace') !== 'replace'
    || !/\p{Script=Han}/u.test(param.value)) return false;

  throwIfCancelled(options.abortSignal);
  try {
    await replaceText(param.value, param.locate);
  } finally {
    throwIfCancelled(options.abortSignal);
  }
  return true;
}

async function callKeyboardTypeText(
  param: KeyboardTypeTextParam,
  pressKey: PressKey,
  replaceText?: ReplaceText,
  retryOptions?: ChineseInputRetryOptions,
): Promise<void> {
  const signal = retryOptions?.abortSignal;
  throwIfCancelled(signal);
  if (!param || typeof param.value !== 'string') {
    throw new Error('KeyboardTypeText 参数 value 必须是字符串');
  }

  const mode = param.mode ?? 'replace';
  let keys: string[];
  try {
    keys = mode === 'clear' ? [] : textToKeyboardSequence(param.value);
  } catch (error) {
    if (error instanceof UnsupportedKeyboardCharacterError
      && await tryChineseInputRetry(param, retryOptions, replaceText)) {
      throwIfCancelled(signal);
      return;
    }
    throw error;
  }

  const keyDelayMs = param.keyDelayMs ?? DEFAULT_KEY_DELAY_MS;
  let target = param.locate;
  if (mode === 'replace' || mode === 'clear') {
    await pressWithDelay(pressKey, 'Control+A', keyDelayMs, signal, target);
    await pressWithDelay(pressKey, 'Backspace', keyDelayMs, signal);
    target = undefined;
  }

  for (const keyName of keys) {
    await pressWithDelay(pressKey, keyName, keyDelayMs, signal, target);
    target = undefined;
  }
  throwIfCancelled(signal);
}

export function createKeyboardTypeTextAction(retryOptions?: ChineseInputRetryOptions): KeyboardTypeTextActionBundle {
  let pressKey: PressKey = async () => {
    throw new Error('KeyboardTypeText 尚未绑定 KeyboardPress 动作');
  };
  let replaceText: ReplaceText | undefined;

  const action: DeviceAction<KeyboardTypeTextParam, void> = {
    name: 'KeyboardTypeText',
    description:
      'Type ASCII text through physical keyboard events without clipboard paste. Use this when clipboard-based input is unavailable.',
    sample: {
      value: '47405',
      mode: 'replace',
    },
    call: (param) => callKeyboardTypeText(param, pressKey, replaceText, retryOptions),
    paramSchema: keyboardTypeTextParamSchema as unknown as DeviceAction<KeyboardTypeTextParam, void>['paramSchema'],
  };

  return {
    action,
    setPressKey: (nextPressKey) => {
      pressKey = nextPressKey;
    },
    setReplaceText: (nextReplaceText) => {
      replaceText = nextReplaceText;
    },
  };
}
