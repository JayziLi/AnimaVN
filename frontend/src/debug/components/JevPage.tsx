import { useCallback, useEffect, useState } from 'react';
import { debugApi, type JevUsage } from '../lib/api';
import type { TagMode } from '../plugins/common';
import {
  JEV_BEFORE_LINES,
  SHARED_PROMPT_KEYS,
  SPEAKER_THRESHOLD,
  jevHealth,
  jevKindStatus,
  tokenText,
  type JevKind,
  type SharedPromptKey,
} from '../plugins/jev';
import type { JevTrial } from '../plugins/jevRun';
import { Advanced, PageHead, PageShell, Section } from './drawer/frame';
import { NavIcon } from './drawer/navIcons';
import { useDrawerSkin } from './drawer/skinContext';
import { Icon } from '../studio/icons';
import { Tip } from './drawer/Tip';
import { JEV_HEALTH_TEXT as HEALTH_TEXT } from './drawer/globalStatus';
import { DecisionConnections, type DecisionControls } from './decision/DecisionConnections';
import { TrialCards } from './decision/TrialCards';
import { PromptField, type JevControls } from './JevSettings';
import { SettingGroup, SettingRow } from './settings/SettingRow';

/**
 * 插件抽屉里单独的「Decision 模型」页(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 第四节):
 * 游戏皮中间 = 模型连接(列表 + 表单)/ 接管模块 / 常规设置 / 高级设置(说话人阈值 · CG 独立队列 · 判定指令);
 * 右边 = 逐句调试(逐句小卡)+ 用量(当前连接 + 所有连接合计)。调试台一列。
 * 代码里还叫 Jev(模式值 'jev'、jev.ts),界面上一律叫 Decision。
 * 各插件页在 Decision 模式下只放自己那道题和门槛,加一行指路到这里(JevSettings.tsx 的 JevPointer)。
 */

type Notify = (kind: 'ok' | 'error', message: string) => void;

/** 「接管模块」的一行 */
export interface JevKindRow {
  kind: JevKind;
  name: string;
  /** 全局设的模式(插件页切的就是它) */
  mode: TagMode;
  onChangeMode: (mode: TagMode) => void;
  /** 插件开关;没有开关的一路算开着 */
  powerOn: boolean;
  /** CG:这张卡没有能出的 CG */
  noAssets?: boolean;
  /** 去这一路的插件页 */
  onDetail: () => void;
}

const SHARED_LABELS: Record<SharedPromptKey, { label: string; placeholders: ('char' | 'user' | 'n' | 'line')[]; rows: number }> = {
  state: { label: '前置通用规则', placeholders: ['char', 'user'], rows: 3 },
  before: { label: '上下文导语', placeholders: ['char', 'user'], rows: 2 },
  speaker: { label: '说话人题干', placeholders: ['n', 'line', 'char', 'user'], rows: 2 },
  speaker_char: { label: '　选项定义：角色', placeholders: ['char', 'user'], rows: 2 },
  speaker_user: { label: '　选项定义：玩家', placeholders: ['char', 'user'], rows: 2 },
  speaker_other: { label: '　选项定义：别人', placeholders: ['char', 'user'], rows: 2 },
  speaker_none: { label: '　选项定义：不是说话', placeholders: ['char', 'user'], rows: 2 },
};

const PERIODS = [
  ['today', '今日'],
  ['week', '近 7 日'],
  ['month', '本月'],
  ['all', '累计'],
] as const;

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export function JevPage({
  jev,
  rows,
  testOk,
  onTested,
  notify,
  cardName,
}: {
  /** 正在聊的那张卡(试判用它最新一条回复;游戏皮空着时那行字用) */
  cardName?: string;
  jev: JevControls;
  rows: readonly JevKindRow[];
  /** 这次打开页面以后测过没有(左栏圆点也看它) */
  testOk: boolean | null;
  onTested: (ok: boolean | null) => void;
  notify: Notify;
}) {
  const { game } = useDrawerSkin();
  const { config, onChangeConfig, keyStatus, defaults } = jev;
  const s = jev.lastStats;
  const health = jevHealth({
    hasKey: Boolean(keyStatus?.has_key),
    anyJevMode: rows.some((r) => r.mode === 'jev'),
    testOk,
    last: s,
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [trial, setTrial] = useState<JevTrial | null>(null);

  // ---- 用量:进页面、每条回复判完、测试 / 试判以后重读 ----
  const [usage, setUsage] = useState<JevUsage | null | 'old'>(null);
  const loadUsage = useCallback(() => {
    debugApi
      .annotateUsage()
      .then(setUsage)
      .catch(() => setUsage('old'));
  }, []);
  useEffect(loadUsage, [loadUsage, s]);

  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
    } catch (e) {
      notify('error', errText(e));
    } finally {
      setBusy(null);
    }
  };
  // 连接表单里的操作:测通了 / 没测通记给左栏圆点;改了连接、key、当前就把「测过没有」清掉;测完重读用量
  const forget = () => onTested(null);
  const connections: DecisionControls = {
    ...jev.connections,
    create: async (input) => {
      const made = await jev.connections.create(input);
      forget();
      return made;
    },
    update: async (id, input) => {
      await jev.connections.update(id, input);
      forget();
    },
    remove: async (id) => {
      await jev.connections.remove(id);
      forget();
    },
    setKey: async (id, key) => {
      await jev.connections.setKey(id, key);
      forget();
    },
    setCurrent: async (id) => {
      await jev.connections.setCurrent(id);
      forget();
    },
    test: async (id) => {
      const isCurrent = jev.connections.list?.find((x) => x.id === id)?.current ?? false;
      try {
        const r = await jev.connections.test(id);
        if (isCurrent) onTested(true);
        return r;
      } catch (e) {
        if (isCurrent) onTested(false);
        throw e;
      } finally {
        loadUsage();
      }
    },
  };
  const runTrial = () =>
    run('trial', async () => {
      setTrial(await jev.onTrial());
      loadUsage();
    });
  const everyoneLine =
    usage && usage !== 'old' ? (
      <div className="dw-muted dc-usage-sum">
        全连接总计:今日 {tokenText(usage.everyone.today.tokens)} · 累计 {tokenText(usage.everyone.all.tokens)} token
      </div>
    ) : null;
  const setPrompt = (k: SharedPromptKey, v: string | null) => onChangeConfig({ ...config, prompts: { ...config.prompts, [k]: v } });

  const speakerRow = (
    <SettingRow
      label="说话人阈值"
      control={{
        kind: 'slider',
        min: SPEAKER_THRESHOLD.min,
        max: SPEAKER_THRESHOLD.max,
        step: 0.05,
        low: '更敢判成别人',
        high: '更不容易漏念',
        format: (v) => v.toFixed(2),
      }}
      value={config.speakerThreshold}
      default={SPEAKER_THRESHOLD.default}
      onChange={(v) => onChangeConfig({ ...config, speakerThreshold: v })}
      tip="jev_speaker"
    />
  );
  const queuesRow = (
    <SettingRow
      label="CG 独立队列"
      control={{ kind: 'toggle' }}
      value={config.twoQueues}
      default={false}
      onChange={(v) => onChangeConfig({ ...config, twoQueues: v })}
      tip="jev_two_queues"
    />
  );
  const promptsBlock = (
    <div className="jev-prompts">
      <span className="jev-prompts-title">
        通用与说话人 <Tip k="jev_prompts" />
      </span>
      {SHARED_PROMPT_KEYS.map((k) => (
        <PromptField
          key={k}
          label={SHARED_LABELS[k].label}
          promptKey={k}
          value={config.prompts[k]}
          defaults={defaults}
          placeholders={SHARED_LABELS[k].placeholders}
          onChange={(v) => setPrompt(k, v)}
          rows={SHARED_LABELS[k].rows}
        />
      ))}
    </div>
  );

  /**
   * 游戏皮:中间 = 模型连接(列表 + 表单)· 接管模块 · 常规设置(上下文句数、画面同步输出)·
   * 高级设置(说话人阈值 · CG 独立队列 · 判定指令);右边 = 逐句调试(逐句小卡)+ 用量(当前连接 + 所有连接合计)。
   * 调试台里照旧一列(下面那份)。
   */
  function renderGame() {
    const routed = rows.filter((r) => r.mode === 'jev' && r.powerOn && !r.noAssets).map((r) => r.name);
    const changedPrompts = SHARED_PROMPT_KEYS.some((k) => config.prompts[k] !== null && config.prompts[k] !== undefined);
    const head = (
      <PageHead
        title="Decision 模型"
        tip="jev_page"
        inUse={{ on: health === 'ok', text: HEALTH_TEXT[health] }}
        tags={[]}
        note={
          s && s.kinds.length > 0
            ? `上一条回复 · ${s.lines} 句 · ${tokenText(s.tokens)} token · 最慢 ${(s.maxMs / 1000).toFixed(2)} 秒${
                s.failed ? ` · ${s.failed} 句没判成${s.error ? `(${s.error})` : ''}` : ''
              }`
            : undefined
        }
      />
    );
    const usageGrid = (
      <>
        {usage === 'old' ? (
          <div className="dw-muted">后端还是旧版,重启后端以后才有用量。</div>
        ) : (
          <div className="dw-usage dc-usage-2">
            {PERIODS.map(([k, name]) => (
              <div key={k}>
                <div className="k">{name}</div>
                <div className="n">{usage ? tokenText(usage.current[k].tokens) : '…'}</div>
                <div className="s">{usage ? usage.current[k].requests.toLocaleString() : '…'} 次请求</div>
              </div>
            ))}
          </div>
        )}
        {everyoneLine}
      </>
    );
    const connSection = (
      <Section title="模型连接" en="Model Connections" tip="decision_connections">
        <DecisionConnections c={connections} notify={notify} />
      </Section>
    );
    const trialSection = (
      <Section
        title="逐句调试"
        en="Sentence Debug"
        tip="jev_trial"
        right={
          <button type="button" className="btn small accent" disabled={busy !== null || !keyStatus?.has_key} onClick={() => void runTrial()}>
            {busy === 'trial' ? '判断中…' : '测试最新回复'}
          </button>
        }
      >
        {trial ? (
          <TrialCards trial={trial} kinds={jev.kinds} connectionName={keyStatus?.connection_name ?? undefined} />
        ) : (
          <div className="dc-muted">
            {keyStatus?.has_key
              ? `${cardName ? `${cardName}最新一条回复` : '最新一条回复'} · 交给 Decision 的:${routed.join(' · ') || '(都是 AI 写)'}`
              : '还没有能用的连接,先在左边「模型连接」里新建一条、填好 key'}
          </div>
        )}
      </Section>
    );
    const usageSection = (
      <Section title="用量统计" en="Usage Statistics" tip="jev_usage">
        {usageGrid}
      </Section>
    );
    const kindsSection = (
      <Section title="接管模块" en="Managed Modules" tip="jev_kinds">
        {rows.map((r) => {
          const st = jevKindStatus({
            mode: r.mode,
            inUse: jev.kinds[r.kind],
            powerOn: r.powerOn,
            hasKey: Boolean(keyStatus?.has_key),
            noAssets: r.noAssets,
          });
          return (
            <div key={r.kind} className="dw-kind">
              <span className="k">
                <NavIcon id={r.kind} size={16} />
                {r.name}
              </span>
              <div className="set-seg" role="radiogroup" aria-label={`${r.name}的标签由谁写`}>
                {(['ai', 'jev'] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    role="radio"
                    aria-checked={r.mode === m}
                    className={r.mode === m ? 'on' : ''}
                    onClick={() => r.mode !== m && r.onChangeMode(m)}
                  >
                    {m === 'ai' ? 'AI 写' : 'Decision'}
                  </button>
                ))}
              </div>
              <span className={`st${r.mode === 'jev' && jev.kinds[r.kind] ? ' on' : ''}`}>{r.mode === 'jev' ? st : ''}</span>
              <button type="button" className="dw-go" aria-label={`去${r.name}插件页`} title={`去${r.name}`} onClick={r.onDetail}>
                <Icon name="chev_r" size={16} />
              </button>
            </div>
          );
        })}
      </Section>
    );
    const common = (
      <>
        {kindsSection}
        <Section title="常规设置" en="General">
          <SettingRow
            label="上下文句数"
            control={{
              kind: 'slider',
              min: JEV_BEFORE_LINES.min,
              max: JEV_BEFORE_LINES.max,
              step: 1,
              format: (v) => (v === 0 ? '关闭' : `${v} 句`),
            }}
            value={config.beforeLines}
            default={JEV_BEFORE_LINES.default}
            onChange={(v) => onChangeConfig({ ...config, beforeLines: v })}
            tip="jev_before"
          />
          <SettingRow
            label="画面同步输出"
            control={{ kind: 'toggle' }}
            value={config.syncText}
            default={true}
            onChange={(v) => onChangeConfig({ ...config, syncText: v })}
            tip="jev_sync"
          />
        </Section>
      </>
    );
    const advanced = (
      <Advanced
        pageId="jev"
        tabs={[
          { id: 'speaker', name: '说话人阈值' },
          { id: 'queues', name: 'CG 独立队列' },
          {
            id: 'prompts',
            name: '判定指令',
            badge: changedPrompts ? '改过' : String(SHARED_PROMPT_KEYS.length),
          },
        ]}
        render={(tab) =>
          tab === 'speaker' ? (
            speakerRow
          ) : tab === 'queues' ? (
            queuesRow
          ) : (
            promptsBlock
          )
        }
      />
    );
    const settingsColumn = (
      <>
        {connSection}
        {common}
        {advanced}
      </>
    );
    // PageShell 的游戏皮:preview 放中间、common 放右边 —— 这一页反过来用:设置在中间,按段测试在右边
    return <PageShell head={head} preview={settingsColumn} common={<>{trialSection}{usageSection}</>} />;
  }

  if (game) return renderGame();

  return (
    <div className="jev-page">
      <PageHead
        title="Decision 模型"
        tip="jev_page"
        inUse={{ on: health === 'ok', text: HEALTH_TEXT[health] }}
        tags={[]}
        note={
          s && s.kinds.length > 0
            ? `上一条回复:判了 ${s.lines} 句 · ${tokenText(s.tokens)} token · 最慢 ${(s.maxMs / 1000).toFixed(2)} 秒${
                s.failed ? ` · ${s.failed} 句没判成${s.error ? `(${s.error})` : ''}` : ''
              }`
            : undefined
        }
      />

      <SettingGroup title="模型连接" tip="decision_connections">
        <DecisionConnections c={connections} notify={notify} />
      </SettingGroup>

      <SettingGroup title="接管模块" tip="jev_kinds">
        {rows.map((r) => (
          <div key={r.kind} className="jev-kind-row">
            <span className="set-label">{r.name}</span>
            <div className="set-seg" role="radiogroup" aria-label={`${r.name}的标签由谁写`}>
              {(['ai', 'jev'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  role="radio"
                  aria-checked={r.mode === m}
                  className={r.mode === m ? 'on' : ''}
                  onClick={() => r.mode !== m && r.onChangeMode(m)}
                >
                  {m === 'ai' ? 'AI 写' : 'Decision'}
                </button>
              ))}
            </div>
            <span className="jev-kind-status">
              {jevKindStatus({
                mode: r.mode,
                inUse: jev.kinds[r.kind],
                powerOn: r.powerOn,
                hasKey: Boolean(keyStatus?.has_key),
                noAssets: r.noAssets,
              })}
            </span>
            <button type="button" className="btn small" onClick={r.onDetail}>
              详情 →
            </button>
          </div>
        ))}
      </SettingGroup>

      <SettingGroup title="常规设置" tip="jev_common">
        <SettingRow
          label="上下文句数"
          control={{
            kind: 'slider',
            min: JEV_BEFORE_LINES.min,
            max: JEV_BEFORE_LINES.max,
            step: 1,
            format: (v) => (v === 0 ? '关闭' : `${v} 句`),
          }}
          value={config.beforeLines}
          default={JEV_BEFORE_LINES.default}
          onChange={(v) => onChangeConfig({ ...config, beforeLines: v })}
          tip="jev_before"
        />
        <SettingRow
          label="画面同步输出"
          control={{ kind: 'toggle' }}
          value={config.syncText}
          default={true}
          onChange={(v) => onChangeConfig({ ...config, syncText: v })}
          tip="jev_sync"
        />
        {speakerRow}
      </SettingGroup>

      <details className="jev-advanced">
        <summary>
          高级设置 <Tip k="jev_advanced" />
        </summary>
        <SettingGroup title="高级设置">
          {queuesRow}
          {promptsBlock}
        </SettingGroup>
      </details>

      <SettingGroup title="逐句调试" tip="jev_trial">
        <div className="jev-trial">
          <button
            type="button"
            className="btn small accent"
            disabled={busy !== null || !keyStatus?.has_key}
            onClick={() => void runTrial()}
          >
            {busy === 'trial' ? '判断中…' : '测试最新回复'}
          </button>
          {trial && <TrialCards trial={trial} kinds={jev.kinds} connectionName={keyStatus?.connection_name ?? undefined} />}
        </div>
      </SettingGroup>

      <SettingGroup title="用量统计" tip="jev_usage">
        {usage === 'old' ? (
          <div className="jev-usage-note">后端还是旧版,重启后端以后才有用量。</div>
        ) : (
          <div className="jev-usage">
            {PERIODS.map(([k, name]) => (
              <div key={k} className="jev-usage-tile">
                <span className="jev-usage-name">{name}</span>
                <span className="jev-usage-num">{usage ? tokenText(usage.current[k].tokens) : '…'}</span>
                <span className="jev-usage-sub">token · {usage ? usage.current[k].requests.toLocaleString() : '…'} 次请求</span>
              </div>
            ))}
          </div>
        )}
        {everyoneLine}
      </SettingGroup>
    </div>
  );
}
