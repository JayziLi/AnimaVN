import { useEffect, useState } from 'react';
import type { DecisionConnection, DecisionConnectionInput, DecisionFormat } from '../../lib/api';
import { DECISION_TEMPLATES, FORMATS, FORMAT_DEFAULTS, FORMAT_LABEL, canSave, templateInput, type DecisionTemplate } from '../../plugins/decisionConnections';
import { DeleteButton } from '../pluginFields';
import { SettingRow } from '../settings/SettingRow';
import './decision.css';

/**
 * Decision 模型页中间的「模型连接」(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 4.1):
 * 一行一条连接(当前的实心点、名字、格式、测没测通的小圆点、设为当前),点一行在下面展开它的表单;
 * 「+ 新建连接」选模板,填好再存(要填地址的模板不填存不了)。key 只能写,已设置时写「已设置 · 填新的就换掉」。
 */

export interface DecisionControls {
  /** null = 后端还是旧版 */
  list: DecisionConnection[] | null;
  create: (input: DecisionConnectionInput) => Promise<DecisionConnection>;
  update: (id: string, input: DecisionConnectionInput) => Promise<void>;
  remove: (id: string) => Promise<void>;
  setKey: (id: string, key: string) => Promise<void>;
  setCurrent: (id: string) => Promise<void>;
  test: (id: string) => Promise<{ ms: number }>;
}

type Notify = (kind: 'ok' | 'error', message: string) => void;
type Tested = Record<string, { ok: boolean; text: string }>;

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const inputOf = (c: DecisionConnection): DecisionConnectionInput => ({ name: c.name, format: c.format, url: c.url, model: c.model });
const sameInput = (a: DecisionConnectionInput, b: DecisionConnectionInput) =>
  a.name === b.name && a.format === b.format && a.url === b.url && a.model === b.model;

export function DecisionConnections({ c, notify }: { c: DecisionControls; notify: Notify }) {
  const list = c.list;
  const current = list?.find((x) => x.current) ?? null;
  const [selected, setSelected] = useState<string | null>(null);
  /** 正在新建:用的哪个模板 */
  const [creating, setCreating] = useState<DecisionTemplate | null>(null);
  const [menu, setMenu] = useState(false);
  const [draft, setDraft] = useState<DecisionConnectionInput | null>(null);
  const [keyDraft, setKeyDraft] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [tested, setTested] = useState<Tested>({});
  const sel = creating ? null : (list?.find((x) => x.id === (selected ?? current?.id)) ?? list?.[0] ?? null);

  // 换了一条就丢掉没存的草稿
  useEffect(() => {
    setKeyDraft('');
    if (!creating) setDraft(null);
  }, [sel?.id, creating]);

  if (list === null) return <div className="dc-muted">后端还是旧版,重启后端以后才有连接列表。</div>;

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

  const startCreate = (t: DecisionTemplate) => {
    setMenu(false);
    setCreating(t);
    setDraft(templateInput(t, list));
    setKeyDraft('');
  };

  const shown: DecisionConnectionInput | null = draft ?? (sel ? inputOf(sel) : null);
  const dirty = creating !== null || (sel !== null && shown !== null && !sameInput(shown, inputOf(sel)));
  const defaults = (fmt: DecisionFormat) => FORMAT_DEFAULTS[fmt];

  const save = () =>
    run('save', async () => {
      if (!shown) return;
      if (creating) {
        const made = await c.create(shown);
        if (keyDraft.trim()) await c.setKey(made.id, keyDraft.trim());
        setCreating(null);
        setDraft(null);
        setSelected(made.id);
        notify('ok', `已新建「${made.name}」`);
        return;
      }
      if (!sel) return;
      if (dirty) await c.update(sel.id, shown);
      if (keyDraft.trim()) await c.setKey(sel.id, keyDraft.trim());
      setDraft(null);
      setKeyDraft('');
      notify('ok', `「${shown.name}」已保存`);
    });

  const test = (x: DecisionConnection) =>
    run('test', async () => {
      try {
        const r = await c.test(x.id);
        setTested((t) => ({ ...t, [x.id]: { ok: true, text: `通了 · ${(r.ms / 1000).toFixed(2)} 秒` } }));
      } catch (e) {
        setTested((t) => ({ ...t, [x.id]: { ok: false, text: errText(e) } }));
      }
    });

  const envFixed = list.some((x) => x.env);
  const set = (patch: Partial<DecisionConnectionInput>) => shown && setDraft({ ...shown, ...patch });
  const fmtDefaults = shown ? defaults(shown.format) : null;

  return (
    <div className="dc-conns">
      <div className="dc-list" role="list" aria-label="Decision 模型的连接">
        {list.map((x) => {
          const t = tested[x.id];
          return (
            <div key={x.id} role="listitem" className={`dc-row${x.id === sel?.id ? ' sel' : ''}`}>
              <button type="button" className="dc-row-main" onClick={() => { setCreating(null); setSelected(x.id); }}>
                <i className={`dc-cur${x.current ? ' on' : ''}`} aria-hidden="true" />
                <span className="dc-name">{x.name}</span>
                <span className="dc-fmt">{FORMAT_LABEL[x.format]}</span>
                <i
                  className={`dc-dot ${!x.has_key ? 'missing' : t ? (t.ok ? 'ok' : 'bad') : 'idle'}`}
                  title={!x.has_key ? '还没填 key' : t ? t.text : '还没测'}
                  aria-hidden="true"
                />
              </button>
              {x.current ? (
                <span className="dc-cur-text">当前使用</span>
              ) : envFixed ? null : (
                <button
                  type="button"
                  className="btn small"
                  disabled={busy !== null}
                  onClick={() => void run('current', async () => { await c.setCurrent(x.id); notify('ok', `已设为默认:「${x.name}」`); })}
                >
                  设为默认
                </button>
              )}
            </div>
          );
        })}
        {list.length === 0 && !creating && <div className="dc-muted">还没有连接,点下面「+ 新建连接」选一家。</div>}
      </div>

      <div className="dc-new">
        <button type="button" className="btn small" disabled={busy !== null} aria-expanded={menu} onClick={() => setMenu(!menu)}>
          + 新建连接
        </button>
        {menu && (
          <div className="dc-menu" role="menu">
            {DECISION_TEMPLATES.map((t) => (
              <button key={t.id} type="button" role="menuitem" onClick={() => startCreate(t)}>
                {t.name}
                <span>{FORMAT_LABEL[t.format]}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {sel?.env ? (
        <div className="dc-form">
          <span className="dc-muted">这条来自后端环境变量 JEV_API_KEY,这里改不了,而且固定为默认。</span>
        </div>
      ) : shown && fmtDefaults ? (
        <div className="dc-form" aria-label={creating ? '新建连接' : `「${sel?.name ?? ''}」的设置`}>
          {creating && <div className="dc-form-title">新建 · {creating.name}</div>}
          <SettingRow
            label="名称"
            control={{ kind: 'custom', render: () => <input className="text-input set-text" aria-label="连接名称" value={shown.name} onChange={(e) => set({ name: e.target.value })} /> }}
          />
          <SettingRow
            label="类型"
            tip="decision_format"
            control={{
              kind: 'custom',
              render: () => (
                <div className="set-seg" role="radiogroup" aria-label="类型">
                  {FORMATS.map((f) => (
                    <button key={f} type="button" role="radio" aria-checked={shown.format === f} className={shown.format === f ? 'on' : ''} onClick={() => set({ format: f })}>
                      {FORMAT_LABEL[f]}
                    </button>
                  ))}
                </div>
              ),
            }}
          />
          <SettingRow
            label="Base URL"
            tip="decision_url"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text mono"
                  aria-label="Base URL"
                  value={shown.url}
                  placeholder={creating?.urlHint ?? (sel && sel.format === shown.format ? sel.default_url : fmtDefaults.url)}
                  onChange={(e) => set({ url: e.target.value })}
                />
              ),
            }}
          />
          <SettingRow
            label="API Key"
            tip="decision_key"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text"
                  type="password"
                  autoComplete="off"
                  aria-label="API Key"
                  value={keyDraft}
                  placeholder={sel?.has_key ? '已设置 · 填新的就换掉' : '粘贴这家给的 key'}
                  onChange={(e) => setKeyDraft(e.target.value)}
                />
              ),
            }}
          />
          <SettingRow
            label="模型名"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text mono"
                  aria-label="模型名"
                  value={shown.model}
                  placeholder={sel && sel.format === shown.format ? sel.default_model : fmtDefaults.model}
                  onChange={(e) => set({ model: e.target.value })}
                />
              ),
            }}
          />
          <div className="dc-actions">
            <button
              type="button"
              className="btn small accent"
              disabled={busy !== null || !canSave(shown, creating ?? undefined) || (!dirty && !keyDraft.trim())}
              onClick={() => void save()}
            >
              {busy === 'save' ? '保存中…' : '保存'}
            </button>
            {creating ? (
              <button type="button" className="btn small" onClick={() => { setCreating(null); setDraft(null); }}>
                取消
              </button>
            ) : (
              sel && (
                <>
                  <button type="button" className="btn small" disabled={busy !== null || !sel.has_key || dirty} onClick={() => void test(sel)}>
                    {busy === 'test' ? '测试中…' : '测试'}
                  </button>
                  <DeleteButton
                    disabled={busy !== null}
                    onConfirm={() => void run('delete', async () => { await c.remove(sel.id); setSelected(null); notify('ok', `已删除「${sel.name}」`); })}
                  />
                  {tested[sel.id] && <span className={`dc-test ${tested[sel.id].ok ? 'ok' : 'bad'}`}>{tested[sel.id].text}</span>}
                </>
              )
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
