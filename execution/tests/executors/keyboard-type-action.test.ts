import assert from 'node:assert/strict';
import test from 'node:test';
import type { LocateResultElement } from '@midscene/core';
import { createKeyboardTypeTextAction, textToKeyboardSequence } from '../../executors/keyboard-type-action.js';

const target: LocateResultElement = {
  description: '输入框', center: [10, 20], rect: { left: 1, top: 2, width: 30, height: 40 },
};

test('ASCII 文本映射为底层键盘序列', () => {
  assert.deepEqual(textToKeyboardSequence('47405'), ['4', '7', '4', '0', '5']);
  assert.deepEqual(textToKeyboardSequence('QATAR AIRWAYS'), [
    'Shift+Q', 'Shift+A', 'Shift+T', 'Shift+A', 'Shift+R', 'Space',
    'Shift+A', 'Shift+I', 'Shift+R', 'Shift+W', 'Shift+A', 'Shift+Y', 'Shift+S',
  ]);
  assert.deepEqual(textToKeyboardSequence('abc_123@example.com'), [
    'a', 'b', 'c', 'Shift+-', '1', '2', '3', 'Shift+2', 'e', 'x', 'a', 'm', 'p', 'l', 'e', '.', 'c', 'o', 'm',
  ]);
  assert.throws(() => textToKeyboardSequence('中文'), /ASCII/);
});

test('KeyboardTypeText replace 先清空再逐键输入', async () => {
  const keyboardTypeText = createKeyboardTypeTextAction({ isReplay: () => true });
  keyboardTypeText.setReplaceText(async () => { assert.fail('ASCII 输入不应走剪贴板'); });
  const pressedKeys: Array<{ keyName: string; hasTarget: boolean }> = [];
  keyboardTypeText.setPressKey(async (keyName, pressedTarget) => {
    pressedKeys.push({ keyName, hasTarget: pressedTarget === target });
  });
  await keyboardTypeText.action.call({ locate: target, value: 'A', mode: 'replace', keyDelayMs: 0 });
  assert.deepEqual(pressedKeys, [
    { keyName: 'Control+A', hasTarget: true },
    { keyName: 'Backspace', hasTarget: false },
    { keyName: 'Shift+A', hasTarget: false },
  ]);
});

test('仅 Replay 中已定位的汉字替换输入可以补试', async () => {
  let isReplay = false;
  const keyboardTypeText = createKeyboardTypeTextAction({ isReplay: () => isReplay });
  keyboardTypeText.setReplaceText(async () => { assert.fail('此输入不应补试'); });
  keyboardTypeText.setPressKey(async () => { assert.fail('转换失败前不应按键'); });
  const input = { locate: target, value: 'abc中文-12，', keyDelayMs: 0 };
  await assert.rejects(async () => keyboardTypeText.action.call(input), /ASCII/);
  isReplay = true;
  await assert.rejects(async () => keyboardTypeText.action.call({ ...input, locate: undefined }), /ASCII/);
  await assert.rejects(async () => keyboardTypeText.action.call({ ...input, mode: 'append' }), /ASCII/);
  await assert.rejects(async () => keyboardTypeText.action.call({ ...input, value: 'abc，' }), /ASCII/);
});

test('已取消的 Replay 不粘贴中文输入', async () => {
  const keyboardTypeText = createKeyboardTypeTextAction({ isReplay: () => true, abortSignal: AbortSignal.abort() });
  keyboardTypeText.setReplaceText(async () => { assert.fail('取消后不应粘贴'); });
  await assert.rejects(async () => keyboardTypeText.action.call({ locate: target, value: '中文' }), /已取消/);
});

test('输入开始前取消时不发送清空按键', async () => {
  const keyboardTypeText = createKeyboardTypeTextAction({ abortSignal: AbortSignal.abort() });
  keyboardTypeText.setPressKey(async () => { assert.fail('取消后不应按键'); });
  await assert.rejects(async () => keyboardTypeText.action.call({ locate: target, value: 'abc' }), /电脑操作已取消/);
});

test('替换和清空模式在全选期间取消时不发送 Backspace', async () => {
  for (const mode of ['replace', 'clear'] as const) {
    const controller = new AbortController();
    const keyboardTypeText = createKeyboardTypeTextAction({ abortSignal: controller.signal });
    const pressedKeys: string[] = [];
    keyboardTypeText.setPressKey(async key => {
      pressedKeys.push(key);
      controller.abort();
    });
    await assert.rejects(async () => keyboardTypeText.action.call({ value: 'abc', mode }), /电脑操作已取消/);
    assert.deepEqual(pressedKeys, ['Control+A']);
  }
});

for (const [stopAfter, expectedKeys] of [['a', ['a']], ['c', ['a', 'b', 'c']]] as const) {
  test(`按键 ${stopAfter} 执行期间取消时返回取消异常`, async () => {
    const controller = new AbortController();
    const keyboardTypeText = createKeyboardTypeTextAction({ abortSignal: controller.signal });
    const pressedKeys: string[] = [];
    keyboardTypeText.setPressKey(async key => {
      pressedKeys.push(key);
      if (key === stopAfter) controller.abort();
    });
    await assert.rejects(async () => keyboardTypeText.action.call({
      value: 'abc', mode: 'typeOnly', keyDelayMs: 0,
    }), /电脑操作已取消/);
    assert.deepEqual(pressedKeys, expectedKeys);
  });
}

test('按键间延迟收到取消立即结束', { timeout: 2000 }, async () => {
  const controller = new AbortController();
  const keyboardTypeText = createKeyboardTypeTextAction({ abortSignal: controller.signal });
  const pressedKeys: string[] = [];
  keyboardTypeText.setPressKey(async key => {
    pressedKeys.push(key);
    setImmediate(() => controller.abort());
  });
  await assert.rejects(async () => keyboardTypeText.action.call({
    value: 'ab', mode: 'append', keyDelayMs: 5000,
  }), /电脑操作已取消/);
  assert.deepEqual(pressedKeys, ['a']);
});
