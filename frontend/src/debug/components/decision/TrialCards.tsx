import type { JevDecision, JevKinds } from '../../plugins/jev';
import type { JevTrial } from '../../plugins/jevRun';
import './decision.css';

/**
 * Decision 模型页右边的「逐句调试」:用最新一条回复判一遍,每句一张小卡
 * (设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 4.2)。
 * 第一行序号 + 句子;第二行一排小签。换了的带「→」和把握;选了别的但没过门槛的变淡。
 */

const SPEAKER_NAME: Record<string, string> = { char: '角色', user: '玩家', other: '别人', none: '不是说话' };

export interface Chip {
  text: string;
  faint?: boolean;
}

const num = (v: number) => v.toFixed(2);
const withConf = (v: number | undefined) => (v === undefined ? '' : ` ${num(v)}`);

export function lineChips(d: JevDecision, kinds: JevKinds): Chip[] {
  const out: Chip[] = [];
  const near = d.near ?? {};
  if ((kinds.sprite || kinds.player) && d.speaker) {
    // 没过门槛时 speaker 记成角色,confidence 是判的那个人的把握,别把它安在「角色」上
    out.push({ text: `${SPEAKER_NAME[d.speaker]}${near.speaker ? '' : withConf(d.confidence.speaker)}` });
    if (near.speaker) out.push({ text: `${SPEAKER_NAME[near.speaker[0]] ?? near.speaker[0]} ${num(near.speaker[1])}`, faint: true });
  }
  if (kinds.sprite && d.emotion) out.push({ text: `${d.emotion}${withConf(d.confidence.emotion)}` });
  if (kinds.bg) {
    if (d.bg) out.push({ text: `场景 → ${d.bg}${withConf(d.confidence.bg)}` });
    else if (near.bg) out.push({ text: `场景 ${near.bg[0]} ${num(near.bg[1])}`, faint: true });
  }
  if (kinds.bgm) {
    if (d.bgm) out.push({ text: `BGM → ${d.bgm}${withConf(d.confidence.bgm)}` });
    else if (near.bgm) out.push({ text: `BGM ${near.bgm[0]} ${num(near.bgm[1])}`, faint: true });
  }
  if (kinds.cg) {
    if (d.cg) out.push({ text: `CG → ${d.cg}${withConf(d.confidence.cg)}` });
    else if (d.cg_off) out.push({ text: `收起 CG${withConf(d.confidence.cg)}` });
    else if (near.cg) out.push({ text: `CG ${near.cg[0]} ${num(near.cg[1])}`, faint: true });
  }
  return out;
}

export function TrialCards({ trial, kinds, connectionName }: { trial: JevTrial; kinds: JevKinds; connectionName?: string }) {
  const s = trial.stats;
  return (
    <div className="dc-trial">
      <span className="dc-trial-sum">
        {trial.lines.length} 句 · {s.requests} 次请求 · {(trial.ms / 1000).toFixed(2)} 秒 · {s.tokens.toLocaleString()} token
        {connectionName ? ` · ${connectionName}` : ''}
      </span>
      {trial.lines.map((l) => {
        const failed = l.decision === 'failed';
        const d = l.decision && l.decision !== 'failed' ? l.decision : null;
        const chips = d ? lineChips(d, kinds) : [];
        return (
          <div key={l.index} className={`dc-line${failed ? ' failed' : ''}`}>
            <div className="dc-line-text">
              <b>{l.index + 1}</b>
              <span>{l.text}</span>
            </div>
            <div className="dc-chips">
              {failed ? (
                <span className="dc-chip warn">没判成{s.error ? `:${s.error}` : ''}</span>
              ) : chips.length > 0 ? (
                chips.map((c) => (
                  <span key={c.text} className={`dc-chip${c.faint ? ' faint' : ''}`}>
                    {c.text}
                  </span>
                ))
              ) : (
                <span className="dc-chip faint">没问</span>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
