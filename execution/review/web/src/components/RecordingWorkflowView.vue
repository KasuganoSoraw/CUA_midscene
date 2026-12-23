<script setup lang="ts">
import { skillGenerationProgress } from '../recording-progress';
import folderIcon from '../assets/ucd/record-floder.svg';
import copyIcon from '../assets/ucd/record-copy.svg';
import importantIcon from '../assets/ucd/record-important.svg';
import videoIcon from '../assets/ucd/video.svg';
import logIcon from '../assets/ucd/event-log.svg';
import playIcon from '../assets/ucd/record-play.svg';
import reportIcon from '../assets/ucd/record-report.svg';
import loadingIcon from '../assets/ucd/workflow-loading.svg';
import { Marked } from 'marked';
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import App from '../App.vue';
import RecordingWorkspace from './RecordingWorkspace.vue';
import { api, request } from '../api';
import { useI18n } from '../i18n';
import type { RecordingCard } from '../../../shared/recording-cards';
import type { ReviewRecording } from '../../../shared/types';
import { generatedSkillName, type WorkflowStatus, type WorkflowResult } from '../../../shared/workflow';
const props = defineProps<{ card: RecordingCard }>();
const { locale, t } = useI18n();
const status = ref<WorkflowStatus>();
const error = ref('');
const actionBusy = ref(false);
const selectedStep = ref<1 | 2>();
const recordingVisited = ref(false);
const result = ref<WorkflowResult>();
type ResultTab = 'steps' | 'overview' | 'assets';
const resultTabOrder: ResultTab[] = ['steps', 'overview', 'assets'];
const resultTab = ref<ResultTab>('steps');
const stepsVisited = ref(true);
const showResult = ref(false);
const recording = ref<ReviewRecording>();
const preview = ref<'video' | 'log'>();
const logPreview = ref('');
const previewDialog = ref<HTMLDialogElement>();
const assetOpening = ref(false);
watch(preview, async value => {
  await nextTick();
  if (value) previewDialog.value?.showModal(); else previewDialog.value?.close();
});
function selectResultTab(tab: ResultTab): void {
  resultTab.value = tab;
  if (tab === 'steps') stepsVisited.value = true;
  if (tab === 'assets' && !recording.value) void loadRecording();
}
function moveResultTab(direction: 1 | -1): void {
  const index = resultTabOrder.indexOf(resultTab.value);
  const next = resultTabOrder[(index + direction + resultTabOrder.length) % resultTabOrder.length];
  selectResultTab(next);
  document.getElementById(`skill-${next}-tab`)?.focus();
}
function formatSize(size: number | undefined): string {
  if (size === undefined) return t('common.notFound');
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}
async function loadRecording(): Promise<void> {
  const id = status.value?.recordingId;
  if (!id) return;
  try { recording.value = await api.recording(id); }
  catch (cause) { showToast(cause instanceof Error ? cause.message : String(cause), true); }
}
async function previewAsset(kind: 'video' | 'log'): Promise<void> {
  if (!recording.value) return;
  try {
    if (kind === 'log') {
      const response = await fetch(`/api/recordings/${encodeURIComponent(recording.value.id)}/assets/log`);
      const value = await response.json();
      if (!response.ok) throw new Error(value.error);
      logPreview.value = value.text + (value.truncated ? '\n' + t('workflow.logTruncated') : '');
    }
    preview.value = kind;
  } catch (cause) {
    showToast(cause instanceof Error ? cause.message : String(cause), true);
  }
}
async function openRecordingFolder(): Promise<void> {
  if (!recording.value || assetOpening.value) return;
  assetOpening.value = true;
  try { await api.openRecordingFolder(recording.value.id); }
  catch (cause) { showToast(cause instanceof Error ? cause.message : String(cause), true); }
  finally { assetOpening.value = false; }
}
function showResultPage(): void {
  if (!showResult.value) void loadRecording();
  showResult.value = true;
}
function reRecord(): void {
  showResult.value = false;
  selectedStep.value = 1;
  recordingVisited.value = true;
}
async function savedSteps(): Promise<void> {
  showToast(t('workflow.stepsSaved'));
  try { result.value = await request(`${root}/result`); }
  catch (cause) { showToast(cause instanceof Error ? cause.message : String(cause), true); }
}
const toast = ref<{ message: string; error: boolean }>();
let toastTimer: ReturnType<typeof setTimeout> | undefined;
function showToast(message: string, error = false): void {
  if (disposed) return;
  if (toastTimer) clearTimeout(toastTimer);
  toast.value = { message, error };
  toastTimer = setTimeout(() => { toast.value = undefined; }, error ? 4000 : 2500);
}
const openingDirectory = ref(false);
const invocation = computed(() => result.value ? `[${result.value.name}](skill://${result.value.name}) ${t('workflow.invoke')}` : '');
const root = `/api/recording-cards/${encodeURIComponent(props.card.id)}`;
let poll: ReturnType<typeof setInterval> | undefined;
let fetching = false;
let disposed = false;
// 保留 Markdown 排版，预览不加载外部图片、不生成链接或原始 HTML。
const markdown = new Marked({
  renderer: {
    html: () => '',
    image: () => '',
    link({ tokens }) { return this.parser.parseInline(tokens); },
  },
});
const renderedContent = computed(() =>
  markdown.parse((result.value?.content ?? '').replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, ''), { async: false }),
);
const phase = computed(() => status.value?.phase ?? 'idle');
const activeStep = computed(() => selectedStep.value ?? (phase.value === 'idle' ? 1 : 2));
function selectStep(step: 1 | 2): void {
  selectedStep.value = step;
  if (step === 1) { recordingVisited.value = true; showResult.value = false; }
  else if (phase.value === 'done') showResultPage();
  else { showResult.value = false; void refresh(); }
}
async function generateSkill(): Promise<void> {
  if (running.value || actionBusy.value) { showToast(t('workflow.generationBusy'), true); return; }
  await action('analyze');
}
const displayLog = computed(() => (status.value?.log ?? '').replace(/^CUA_TRACE_PROGRESS .*\r?\n?/gm, ''));
const progress = computed(() => skillGenerationProgress(status.value?.log ?? '', phase.value));
const progressSteps = computed(() => {
  const value = progress.value;
  if (!value) return undefined;
  const planned = Math.max(value.total - 1, 0);
  return { planned, completed: value.completed, current: Math.min(value.completed + 1, planned) };
});
const running = computed(() => ['analyzing', 'publishing'].includes(phase.value));
const preparedName = computed(() => generatedSkillName(status.value));
const progressHeading = computed(() => {
  if (phase.value === 'analyzing') return t('workflow.generatingTask');
  if (phase.value === 'publishing') return t('workflow.packaging');
  if (phase.value === 'stopped') return t('workflow.stopped');
  if (phase.value === 'editing') return t('workflow.waitingSync');
  if (phase.value === 'failed' && preparedName.value) return t('workflow.syncFailed');
  return t('workflow.generationFailed');
});
async function refresh(): Promise<void> {
  if (fetching || disposed) return;
  fetching = true;
  try {
    const previousPhase = status.value?.phase;
    const next = await request<WorkflowStatus>(`${root}/workflow`);
    if (disposed) return;
    if (status.value?.draftRoot !== next.draftRoot) {
      result.value = undefined;
      resultTab.value = 'steps';
      stepsVisited.value = true;
    }
    status.value = next;
    if (next.phase === 'idle') { recordingVisited.value = true; selectedStep.value = 1; }
    if (next.phase !== 'done') { result.value = undefined; showResult.value = false; }
    if (next.phase === 'editing') status.value = await request<WorkflowStatus>(`${root}/publish`, { method: 'POST' });
    if (status.value?.phase === 'done' && !result.value) result.value = await request(`${root}/result`);
    if (status.value?.phase === 'done' && ['analyzing', 'publishing', 'editing', undefined].includes(previousPhase)) {
      showResultPage();
    }
    error.value = '';
  } catch (cause) {
    error.value = String(cause instanceof Error ? cause.message : cause);
  } finally {
    fetching = false;
  }
}
async function action(name: 'analyze' | 'publish' | 'stop'): Promise<void> {
  actionBusy.value = true;
  error.value = '';
  try {
    status.value = await request<WorkflowStatus>(`${root}/${name}`, {
      method: 'POST',
      ...(name === 'analyze' ? { body: JSON.stringify({ language: locale.value }) } : {}),
    });
    selectedStep.value = 2;
    showResult.value = false;
    result.value = undefined;
    resultTab.value = 'steps';
    stepsVisited.value = true;
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
    showToast(error.value, true);
  } finally {
    actionBusy.value = false;
  }
}
async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(invocation.value);
    showToast(t('workflow.copied'));
  } catch { showToast(t('workflow.copyFailed'), true); }
}
async function openInstallDirectory(): Promise<void> {
  if (openingDirectory.value) return;
  openingDirectory.value = true;
  try {
    await request(`${root}/result/open-folder`, { method: 'POST' });
  } catch (cause) {
    showToast(cause instanceof Error ? cause.message : String(cause), true);
  } finally { openingDirectory.value = false; }
}
onMounted(async () => {
  await refresh();
  poll = setInterval(() => {
    if (running.value) void refresh();
  }, 1000);
});
onUnmounted(() => {
  disposed = true;
  if (poll) clearInterval(poll);
  if (toastTimer) clearTimeout(toastTimer);
});
</script>
<template>
  <section class="recording-workflow">
    <Teleport to="body"><Transition name="workflow-toast"><div v-if="toast" class="workflow-toast" :class="{ error: toast.error }" role="status" aria-live="polite">{{ toast.message }}</div></Transition></Teleport>
    <Teleport to="body"><dialog ref="previewDialog" class="asset-preview" :aria-label="preview === 'video' ? t('workflow.recordedVideo') : t('workflow.eventLog')" @cancel.prevent="preview = undefined"><button autofocus class="secondary" @click="preview = undefined">{{ t('workflow.closePreview') }}</button><video v-if="preview === 'video' && recording" controls autoplay :src="`/api/recordings/${encodeURIComponent(recording.id)}/assets/video`"></video><pre v-else>{{ logPreview }}</pre></dialog></Teleport>
    <nav v-if="!showResult" class="workflow-stepper" :aria-label="t('workflow.phaseAria')">
      <button v-for="(label, index) in [t('workflow.step1'), t('workflow.step3')]" :key="label" type="button"
        :class="{ current: activeStep === index + 1, complete: activeStep > index + 1 }"
        :disabled="index === 1 && phase === 'idle'" :aria-current="activeStep === index + 1 ? 'step' : undefined"
        @click="selectStep(index === 0 ? 1 : 2)">
        <i>{{ index + 1 }}</i>{{ label }}
      </button>
    </nav>
    <div class="workflow-scroll">
      <p v-if="error" class="console-error" role="alert">{{ error }}</p>
      <p v-if="!status" class="catalog-feedback">{{ t('workflow.loading') }}</p>
      <div v-if="status && recordingVisited" v-show="!showResult && activeStep === 1" class="branch-fill">
        <RecordingWorkspace :key="card.id" :card-id="card.id" :recording-id="card.recordingId" :skills-configured="true"
          @analyze="generateSkill" @folder-error="showToast($event, true)" @focus-warning="showToast($event, true)" />
      </div>
      <div v-if="status" v-show="!showResult && activeStep === 2" class="branch-fill">
        <template v-if="running || phase === 'failed' || phase === 'stopped' || phase === 'editing'">
          <div class="workflow-content workflow-progress-wrap">
            <section class="workflow-progress-panel">
              <h2>{{ t('workflow.taskProgress') }}</h2>
              <div class="workflow-progress-message" :class="{ failed: phase === 'failed', stopped: phase === 'stopped' }" :role="running ? 'status' : 'alert'">
                <div v-if="running" class="workflow-progress-bar" :class="{ indeterminate: !progress }" role="progressbar"
                  :aria-label="t('workflow.progressAria')" :aria-valuemin="0" :aria-valuemax="progress?.total" :aria-valuenow="progress?.completed">
                  <span :style="progress ? { width: `${progress.completed / progress.total * 100}%` } : undefined"></span>
                </div>
                <h3>{{ progressHeading }}</h3>
                <div v-if="running" class="workflow-progress-body">
                  <div class="workflow-progress-row">
                    <img class="workflow-progress-spinner" :src="loadingIcon" alt="" aria-hidden="true" />
                    <p>{{ phase === 'analyzing' ? t('workflow.generatingHelp') : t('workflow.publishingHelp') }}</p>
                  </div>
                  <div v-if="phase === 'analyzing' && progressSteps" class="workflow-progress-text">
                    <p>{{ t('workflow.plannedSteps', { total: progressSteps.planned, current: progressSteps.current }) }}</p>
                    <p>{{ t('workflow.generatedSteps', { completed: progressSteps.completed, current: progressSteps.current }) }}</p>
                  </div>
                </div>
                <p v-if="status.error">{{ status.error }}</p>
                <details v-if="phase === 'failed' && displayLog" class="workflow-error-details"><summary>{{ t('workflow.errorDetails') }}</summary><pre>{{ displayLog }}</pre></details>
                <pre v-else-if="displayLog">{{ displayLog }}</pre>
              </div>
            </section>
          </div>
          <div class="workflow-footer">
            <template v-if="!running">
              <button class="secondary" @click="selectStep(1)">{{ t('workflow.backToRecording') }}</button>
              <button class="primary" :disabled="actionBusy" @click="action(preparedName ? 'publish' : 'analyze')">{{ t('workflow.retry') }}</button>
            </template>
            <button v-else-if="phase === 'analyzing'" class="secondary" :disabled="actionBusy" @click="action('stop')">{{ t('workflow.stopTask') }}</button>
          </div>
        </template>
      </div>
      <div v-if="showResult" class="branch-fill">
        <template v-if="phase === 'done' && result">
          <div class="workflow-result-copy">
            <span>{{ t('workflow.copyHint') }}</span>
            <div class="workflow-command"><code>{{ invocation }}</code><button class="workflow-copy-icon" :aria-label="t('workflow.copy')" :title="t('workflow.copy')" @click="copy"><img :src="copyIcon" alt="" /></button></div>
          </div>
          <section class="workflow-skill-panel">
            <header class="workflow-result-header">
              <div class="workflow-result-tabs" role="tablist" :aria-label="t('workflow.resultAria')">
                <button id="skill-steps-tab" role="tab" :aria-selected="resultTab === 'steps'" aria-controls="skill-steps-panel" :tabindex="resultTab === 'steps' ? 0 : -1"
                  @click="selectResultTab('steps')" @keydown.right.prevent="moveResultTab(1)" @keydown.left.prevent="moveResultTab(-1)">{{ t('workflow.skillDetails') }}</button>
                <button id="skill-overview-tab" role="tab" :aria-selected="resultTab === 'overview'" aria-controls="skill-overview-panel" :tabindex="resultTab === 'overview' ? 0 : -1"
                  @click="selectResultTab('overview')" @keydown.right.prevent="moveResultTab(1)" @keydown.left.prevent="moveResultTab(-1)">{{ t('workflow.skillSummary') }}</button>
                <button id="skill-assets-tab" role="tab" :aria-selected="resultTab === 'assets'" aria-controls="skill-assets-panel" :tabindex="resultTab === 'assets' ? 0 : -1"
                  @click="selectResultTab('assets')" @keydown.right.prevent="moveResultTab(1)" @keydown.left.prevent="moveResultTab(-1)">{{ t('workflow.skillAssets') }}</button>
              </div>
              <div id="skill-editor-toolbar" v-show="resultTab === 'steps'" class="workflow-editor-toolbar"></div>
            </header>
            <div v-show="resultTab === 'steps'" id="skill-steps-panel" class="branch-fill" role="tabpanel" aria-labelledby="skill-steps-tab">
              <App v-if="stepsVisited" :key="result.name" :installed-skill-name="result.name" :draft-task-title="card.name"
                editor-toolbar-target="#skill-editor-toolbar" @saved="savedSteps" @save-error="showToast($event, true)" />
            </div>
            <div v-show="resultTab === 'overview'" id="skill-overview-panel" class="workflow-content" role="tabpanel" aria-labelledby="skill-overview-tab">
              <article class="workflow-result-card">
                <header class="workflow-skill-heading">
                  <span class="card-avatar purple">S</span><h2 :title="result.name">{{ result.name }}</h2>
                  <span v-if="result.version" class="workflow-skill-version">{{ result.version.startsWith('v') ? result.version : `v${result.version}` }}</span>
                  <span class="workflow-skill-origin">{{ t('workflow.custom') }}</span>
                </header>
                <div class="workflow-skill-details">
                  <p class="workflow-skill-description">{{ result.description }}</p>
                  <div class="workflow-install-directory"><span>{{ t('workflow.installDir') }}</span><span class="workflow-install-path" :title="result.installPath">{{ result.installPath }}</span>
                    <button class="workflow-copy-icon workflow-install-open" :disabled="openingDirectory" :aria-label="t('workflow.openInstallDir')" :title="t('workflow.openInstallDir')" @click="openInstallDirectory"><img :src="folderIcon" alt="" /></button>
                  </div>
                </div>
              </article>
              <h2 class="workflow-content-label"><img :src="importantIcon" :alt="t('card.required')" />{{ t('workflow.content') }}</h2>
              <article class="workflow-skill-content" v-html="renderedContent"></article>
            </div>
            <div v-show="resultTab === 'assets'" id="skill-assets-panel" class="workflow-content" role="tabpanel" aria-labelledby="skill-assets-tab">
              <div v-if="recording" class="workflow-recording-assets">
                <h2 class="workflow-asset-label">{{ t('workflow.videoFile') }}</h2>
                <div class="workflow-asset"><img :src="videoIcon" alt="" /><span><strong>{{ recording.video?.name ?? t('workflow.videoMissing') }}</strong><small>{{ formatSize(recording.video?.size) }}　{{ recording.screen?.width }}×{{ recording.screen?.height }}</small></span><span class="asset-open"><button class="workflow-asset-action" :aria-label="t('workflow.play')" :title="t('workflow.play')" @click="previewAsset('video')"><img :src="playIcon" alt="" /></button><button class="workflow-asset-action" :disabled="assetOpening" :aria-busy="assetOpening" :aria-label="t('workflow.openFolder')" :title="assetOpening ? t('workflow.openingFolder') : t('workflow.openFolder')" @click="openRecordingFolder"><img :src="folderIcon" class="workflow-folder-icon" alt="" /></button></span></div>
                <h2 class="workflow-asset-label">{{ t('workflow.eventLog') }}</h2>
                <div class="workflow-asset"><img :src="logIcon" alt="" /><span><strong>{{ recording.eventLog?.name ?? t('workflow.logMissing') }}</strong><small>{{ formatSize(recording.eventLog?.size) }}</small></span><span class="asset-open"><button class="workflow-asset-action" :aria-label="t('workflow.viewLog')" :title="t('workflow.viewLog')" @click="previewAsset('log')"><img :src="reportIcon" alt="" /></button><button class="workflow-asset-action" :disabled="assetOpening" :aria-busy="assetOpening" :aria-label="t('workflow.openFolder')" :title="assetOpening ? t('workflow.openingFolder') : t('workflow.openFolder')" @click="openRecordingFolder"><img :src="folderIcon" class="workflow-folder-icon" alt="" /></button></span></div>
              </div>
              <p v-else class="catalog-feedback">{{ t('workflow.loadingAssets') }}</p>
            </div>
          </section>
          <div class="workflow-footer">
            <button class="primary" @click="reRecord">{{ t('workflow.reRecord') }}</button>
          </div>
        </template>
        <div v-else-if="phase === 'done'" class="catalog-feedback">
          <button v-if="error" class="secondary" @click="refresh">{{ t('workflow.reloadResult') }}</button>
          <span v-else>{{ t('workflow.loadingResult') }}</span>
        </div>
      </div>
    </div>
  </section>
</template>
