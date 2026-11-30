/**
 * 手机局内菜单的「素材」页(11-07 用户在效果图里挑了 A,画布 claude.ai/artifact/GvKmhRn83L3vd6wtwup1uJ):
 *
 *   素材   四行:立绘 / 背景 / BGM / CG,底下小字是她在用的(样子照存档格)
 *   包列表 在用的在前,其他按名字;CG 最上面多一行「不用」(点了直接关)
 *   看一眼再换 立绘 / 背景 / CG:上面实机预览,下面一排差分 / 背景 / CG 点着看;BGM:曲目表 ▶ 试听
 *              最下面「给「她」用」
 *
 * 往里点的两层盖住整个菜单:挂到 .vn-menu 上(放在页里会被 .vn-menu-body 的层级压在页头下面),顶上一条细栏 + 「‹ 上一层」。
 * 电脑上还是 AssetLibrary 三栏;这一页只在窄屏用(DebugApp 按 useIsMobile 挑,和 VNScreen 的 narrow 同一个断点)。
 * 换法、提示和电脑版素材页页头「给她用」一样(phoneAssetsModel)。
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { debugApi, sceneFileUrl, spriteImageUrl } from '../../lib/api';
import type { Notify } from '../../studio/types';
import { bgmPlayer, useBgm } from '../../vn/bgm';
import { blobThumbUrl, forgetCardBackgrounds, libraryApi, type CardBindingWriter } from '../libraryApi';
import { KIND_INFO, type LibraryItem } from '../libraryModel';
import { PHONE_KINDS, PHONE_KIND_EN, giveTo, inUse, packGroups, usedMessage, usingLine, type PhoneKind } from './phoneAssetsModel';
import './phoneAssets.css';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

type Lists = Record<PhoneKind, LibraryItem[] | null>;
const NO_LISTS: Lists = { sprite: null, bg: null, bgm: null, cg: null };

/** 预览页里的一张图(差分 / 背景 / CG)或一首曲子 */
interface Pic {
  id: string;
  label: string;
  thumb: string | null;
  full: string | null;
  /** 背景:竖屏时对准横图的哪儿(0 最左、100 最右),和游戏里手机竖屏一样裁 */
  focusX?: number;
}

export interface PhoneAssetsProps {
  /** 游戏里现在这张卡 */
  card: { id: string; name: string };
  /** 改卡的绑定(DebugApp 的 libraryBindings:当前卡写完游戏里马上换) */
  bindings: CardBindingWriter;
  /** 换完了:包上「被几张卡用」、游戏里的包列表跟着变 */
  onChanged: (kind: PhoneKind) => void;
  notify: Notify;
  /** 现在这一幕的背景:立绘预览的底、细栏的图;没有背景是 null */
  sceneSrc: string | null;
}

// ---------------------------------------------------------------- 小图标(24×24、1.5 线宽,和菜单页签同一套画法)

function Chevron({ dir }: { dir: 'left' | 'right' }) {
  return (
    <svg className="pa-chev" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={dir === 'left' ? 'M15 18l-6-6 6-6' : 'M9 6l6 6-6 6'} />
    </svg>
  );
}

function KindIcon({ kind }: { kind: PhoneKind }) {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {kind === 'bgm' ? (
        <>
          <path d="M9 18V5l11-2v13" />
          <circle cx="6" cy="18" r="3" />
          <circle cx="17" cy="16" r="3" />
        </>
      ) : (
        <>
          <rect x="3" y="5" width="18" height="14" rx="2" />
          <path d="M3 16l5-5 4 4 3-3 6 6" />
        </>
      )}
    </svg>
  );
}

function PlayIcon({ playing }: { playing: boolean }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={playing ? 2 : 1.6} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={playing ? 'M9 6v12M15 6v12' : 'M8 5.5v13l10.5-6.5z'} />
    </svg>
  );
}

/** 一行左边的小图:立绘按脸裁(列表里竖着露半身),背景 / CG 铺满,BGM 和没有图的画个图标 */
function Thumb({ kind, item, tall }: { kind: PhoneKind; item: LibraryItem | undefined; tall?: boolean }) {
  if (kind === 'bgm' || !item?.cover_sha) {
    return (
      <span className="pa-th ico">
        <KindIcon kind={kind === 'bgm' ? 'bgm' : 'cg'} />
      </span>
    );
  }
  const cls = kind === 'sprite' ? (tall ? 'tall' : 'face') : 'cover';
  return (
    <span className={`pa-th ${cls}`}>
      <img src={blobThumbUrl(item.cover_sha, kind === 'sprite' ? 240 : 200)} alt="" draggable={false} />
    </span>
  );
}

// ---------------------------------------------------------------- 往里点的两层共用

function Bar({ sceneSrc, back, title, en, onBack }: { sceneSrc: string | null; back: string; title: string; en: string; onBack: () => void }) {
  return (
    <header className="pa-bar">
      {sceneSrc && <img className="pa-bar-bg" src={sceneSrc} alt="" draggable={false} />}
      <button type="button" className="pa-ghost" onClick={onBack}>
        <Chevron dir="left" />
        {back}
      </button>
      <h2 className="pa-bar-title">
        <span className="zh">{title}</span>
        <span className="en">{en}</span>
      </h2>
    </header>
  );
}

function UseButton({ item, cardName, cardId, busy, onUse }: { item: LibraryItem; cardName: string; cardId: string; busy: boolean; onUse: () => void }) {
  const on = item.card_ids.includes(cardId);
  return (
    <button type="button" className={`pa-use${on ? ' on' : ''}`} disabled={on || busy} onClick={onUse}>
      {on ? `「${cardName}」在用` : busy ? '换中…' : `给「${cardName}」用`}
    </button>
  );
}

// ---------------------------------------------------------------- 包列表

function PackList(props: {
  kind: PhoneKind;
  list: LibraryItem[] | null;
  error: string | undefined;
  cardId: string;
  sceneSrc: string | null;
  busy: boolean;
  onBack: () => void;
  onOpen: (id: string) => void;
  onNone: () => void;
}) {
  const { kind, list, cardId } = props;
  const info = KIND_INFO[kind];
  const groups = list ? packGroups(list, cardId) : null;
  const row = (item: LibraryItem, on: boolean) => (
    <button key={item.id} type="button" className={`pa-row${on ? ' on' : ''}`} onClick={() => props.onOpen(item.id)}>
      <Thumb kind={kind} item={item} tall />
      <span className="pa-tx">
        <span className="pa-t">{item.name}</span>
        <span className="pa-s">
          {item.count} {info.unit}
        </span>
      </span>
      {on ? <span className="pa-inuse">在用</span> : <Chevron dir="right" />}
    </button>
  );
  return (
    <div className="pa-layer">
      <Bar sceneSrc={props.sceneSrc} back="素材" title={info.pack} en={PHONE_KIND_EN[kind]} onBack={props.onBack} />
      <div className="pa-scroll">
        {!groups ? (
          <p className="pa-empty">{props.error ?? '读取中…'}</p>
        ) : (
          <>
            {kind === 'cg' && (
              <button type="button" className={`pa-row${groups.using.length === 0 ? ' on' : ''}`} disabled={props.busy} onClick={props.onNone}>
                <span className="pa-th ico">—</span>
                <span className="pa-tx">
                  <span className="pa-t">不用</span>
                </span>
                {groups.using.length === 0 && <span className="pa-inuse">在用</span>}
              </button>
            )}
            {groups.using.length > 0 && <p className="pa-sec">在用</p>}
            {groups.using.map((i) => row(i, true))}
            {groups.others.length > 0 && <p className="pa-sec">其他</p>}
            {groups.others.map((i) => row(i, false))}
            {list?.length === 0 && <p className="pa-empty">还没有{info.pack}</p>}
          </>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 看一眼再换

async function loadPics(kind: PhoneKind, packId: string): Promise<Pic[]> {
  if (kind === 'sprite') {
    const list = await debugApi.listSprites(packId);
    return list
      .filter((s) => s.enabled && s.has_image)
      .sort((a, b) => a.sort - b.sort)
      .map((s) => ({ id: s.id, label: s.label, thumb: s.image_sha ? blobThumbUrl(s.image_sha, 300) : spriteImageUrl(s), full: spriteImageUrl(s) }));
  }
  const list = kind === 'cg' ? await debugApi.listCgAssets(packId) : await debugApi.listSceneAssets(packId);
  return list
    .filter((a) => a.kind === kind && a.enabled && a.has_file)
    .sort((a, b) => a.sort - b.sort)
    .map((a) => ({ id: a.id, label: a.label, thumb: a.data_sha ? blobThumbUrl(a.data_sha, 360) : sceneFileUrl(a), full: sceneFileUrl(a), focusX: a.focus_x }));
}

function PackDetail(props: {
  kind: PhoneKind;
  item: LibraryItem;
  card: { id: string; name: string };
  sceneSrc: string | null;
  /** 她现在的立绘(换背景时站在上面) */
  herSprite: string | null;
  busy: boolean;
  onBack: () => void;
  onUse: () => void;
}) {
  const { kind, item, card } = props;
  const info = KIND_INFO[kind];
  const [pics, setPics] = useState<Pic[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState(0);
  useEffect(() => {
    let alive = true;
    loadPics(kind, item.id).then(
      (list) => alive && setPics(list),
      (e) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [kind, item.id]);

  // BGM 试听:游戏自己的播放器,试听时先停掉在放的,离开这一页还原
  const bgm = useBgm();
  useEffect(() => () => bgmPlayer.stopPreview(), []);
  const toggle = (url: string | null) => {
    if (!url) return;
    if (bgm.preview === url) bgmPlayer.stopPreview();
    else bgmPlayer.startPreview(url);
  };

  const use = <UseButton item={item} cardName={card.name} cardId={card.id} busy={props.busy} onUse={props.onUse} />;
  const status = pics === null ? <p className="pa-empty">{error ?? '读取中…'}</p> : pics.length === 0 ? <p className="pa-empty">这个包是空的</p> : null;

  if (kind === 'bgm') {
    return (
      <div className="pa-layer">
        <Bar sceneSrc={props.sceneSrc} back={info.pack} title={item.name} en={PHONE_KIND_EN.bgm} onBack={props.onBack} />
        <div className="pa-scroll">
          <p className="pa-sec">
            {item.count} {info.unitLong}
          </p>
          {status}
          {pics?.map((p) => {
            const playing = bgm.preview !== null && bgm.preview === p.full;
            return (
              <button key={p.id} type="button" className={`pa-trk${playing ? ' on' : ''}`} onClick={() => toggle(p.full)} aria-label={`${playing ? '停止试听' : '试听'} ${p.label}`}>
                <span className="pa-play">
                  <PlayIcon playing={playing} />
                </span>
                <span className="pa-t">{p.label}</span>
              </button>
            );
          })}
        </div>
        <div className="pa-foot">{use}</div>
      </div>
    );
  }

  const shown = pics?.[sel] ?? null;
  const bgSrc = kind === 'sprite' ? props.sceneSrc : kind === 'bg' ? shown?.full ?? null : null;
  const spSrc = kind === 'sprite' ? shown?.full ?? null : kind === 'bg' ? props.herSprite : null;
  return (
    <div className="pa-layer pa-detail">
      <div className={`pa-stage ${kind}`}>
        {kind === 'cg' ? (
          shown?.full && <img className="pa-stage-cg" src={shown.full} alt={shown.label} draggable={false} />
        ) : (
          <>
            {bgSrc && (
              <img
                className="pa-stage-bg"
                src={bgSrc}
                alt=""
                draggable={false}
                style={kind === 'bg' && shown?.focusX !== undefined ? { objectPosition: `${shown.focusX}% 50%` } : undefined}
              />
            )}
            {spSrc && <img className="pa-stage-sp" src={spSrc} alt="" draggable={false} />}
            <span className="pa-tag">实机预览</span>
          </>
        )}
        <button type="button" className="pa-ghost pa-stage-back" onClick={props.onBack}>
          <Chevron dir="left" />
          {info.pack}
        </button>
      </div>
      <div className="pa-sheet">
        <div className="pa-sheet-head">
          <span className="pa-nm">{item.name}</span>
          <span className="pa-mt">
            {item.count} {info.unitLong}
          </span>
        </div>
        {status ?? (
          <div className={`pa-strip ${kind}`}>
            {pics?.map((p, i) => (
              <button key={p.id} type="button" className={`pa-pic${i === sel ? ' on' : ''}`} onClick={() => setSel(i)}>
                <span className="pa-fr">{p.thumb && <img src={p.thumb} alt="" draggable={false} loading="lazy" />}</span>
                <span className="pa-lb">{p.label}</span>
              </button>
            ))}
          </div>
        )}
        {use}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 整页

export function PhoneAssets({ card, bindings, onChanged, notify, sceneSrc }: PhoneAssetsProps) {
  const [lists, setLists] = useState<Lists>(NO_LISTS);
  const [errors, setErrors] = useState<Partial<Record<PhoneKind, string>>>({});
  const load = useCallback(
    (k: PhoneKind) =>
      libraryApi.list(k).then(
        (list) => setLists((s) => ({ ...s, [k]: list })),
        (e) => setErrors((s) => ({ ...s, [k]: errText(e) })),
      ),
    [],
  );
  useEffect(() => {
    setLists(NO_LISTS);
    for (const k of PHONE_KINDS) void load(k);
  }, [load, card.id]);

  // 往里点到哪:null = 素材那一页;packId null = 包列表
  const [view, setView] = useState<{ kind: PhoneKind; packId: string | null } | null>(null);
  useEffect(() => setView(null), [card.id]);

  // 两层盖在整个菜单上:挂到外面那层 .vn-menu
  const anchor = useRef<HTMLDivElement>(null);
  const [host, setHost] = useState<HTMLElement | null>(null);
  useEffect(() => setHost(anchor.current?.closest<HTMLElement>('.vn-menu') ?? document.body), []);

  // 她现在的立绘(换背景时让她站在上面看):在用的立绘包里排第一的那张
  const spritePack = lists.sprite ? inUse(lists.sprite, card.id)[0]?.id ?? null : null;
  const [herSprite, setHerSprite] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setHerSprite(null);
    if (spritePack) {
      loadPics('sprite', spritePack).then(
        (pics) => alive && setHerSprite(pics[0]?.full ?? null),
        () => undefined,
      );
    }
    return () => {
      alive = false;
    };
  }, [spritePack]);

  const [busy, setBusy] = useState(false);
  const apply = async (kind: PhoneKind, pack: LibraryItem | null) => {
    if (busy) return;
    setBusy(true);
    try {
      await giveTo(
        bindings,
        kind,
        card.id,
        pack?.id ?? null,
        () => debugApi.getCardScenePacks(card.id),
        () => debugApi.getCardCgPacks(card.id),
        lists.cg ?? [],
      );
      forgetCardBackgrounds([card.id]);
      await load(kind);
      onChanged(kind);
      notify('ok', usedMessage(card.name, pack?.name ?? null));
    } catch (e) {
      notify('error', `换失败: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const list = view ? lists[view.kind] : null;
  const pack = view?.packId ? list?.find((i) => i.id === view.packId) ?? null : null;
  let layer: ReactNode = null;
  if (view && pack) {
    layer = (
      <PackDetail
        key={pack.id}
        kind={view.kind}
        item={pack}
        card={card}
        sceneSrc={sceneSrc}
        herSprite={herSprite}
        busy={busy}
        onBack={() => setView({ kind: view.kind, packId: null })}
        onUse={() => void apply(view.kind, pack)}
      />
    );
  } else if (view) {
    layer = (
      <PackList
        kind={view.kind}
        list={list}
        error={errors[view.kind]}
        cardId={card.id}
        sceneSrc={sceneSrc}
        busy={busy}
        onBack={() => setView(null)}
        onOpen={(id) => setView({ kind: view.kind, packId: id })}
        onNone={() => void apply('cg', null)}
      />
    );
  }

  return (
    <div className="pa-home" ref={anchor}>
      <p className="pa-sec">「{card.name}」在用</p>
      {PHONE_KINDS.map((k) => {
        const l = lists[k];
        return (
          <button key={k} type="button" className="pa-row" onClick={() => setView({ kind: k, packId: null })}>
            <Thumb kind={k} item={l ? inUse(l, card.id)[0] : undefined} />
            <span className="pa-tx">
              <span className="pa-t serif">{KIND_INFO[k].tab}</span>
              <span className="pa-s">{l ? usingLine(k, l, card.id) : errors[k] ?? '读取中…'}</span>
            </span>
            <Chevron dir="right" />
          </button>
        );
      })}
      {layer && host && createPortal(layer, host)}
    </div>
  );
}
