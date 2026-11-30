import { describe, expect, it, vi } from 'vitest';
import type { PackSprite, StoredCard } from '../lib/api';
import type { PickDetail } from './pickDetail';

/** 假后端:这张卡现在挂的立绘包(几张图)、卡上记的上次对话、描述 */
const db = vi.hoisted(() => ({
  sprites: [] as { id: string; label: string }[],
  lastChat: 'chatOld',
  description: '旧描述',
  /** 背景栏挂的包(每个包里一张背景) */
  bgPacks: [] as string[],
  /** 去后端读过哪些卡(按顺序) */
  fetched: [] as string[],
}));

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  debugApi: {
    getCard: async (id: string) => {
      db.fetched.push(id);
      return { id, name: '星绘', description: db.description, last_chat_id: db.lastChat } as unknown as StoredCard;
    },
    listCardSprites: async () =>
      db.sprites.map((s, i) => ({ ...s, aliases: [], has_image: true, enabled: true, sort: i, face_scan: null }) as unknown as PackSprite),
    getCardScenePacks: async () => ({ bg: db.bgPacks, bgm: [] }),
    listSceneAssets: async (pack: string) => [
      { id: `${pack}-bg`, pack_id: pack, kind: 'bg', enabled: true, has_file: true, file_version: 1, source: 'scene' },
    ],
  },
}));

const { forgetPickDetail, hasPickDetail, loadPickDetail, refreshPickDetails } = await import('./pickDetail');

const pack = (name: string, n: number) => Array.from({ length: n }, (_, i) => ({ id: `${name}-${i}`, label: `表情${i}` }));

describe('loadPickDetail:进选角色页时拉每张卡的立绘、卡内容', () => {
  it('拉过的直接给缓存里那份(首帧马上能画);fresh 时重拉一份新的,缓存也换成新的', async () => {
    // 开屏时预拉过一次:A 包 8 张,上次对话是旧的那段
    db.sprites = pack('A', 8);
    const first = await loadPickDetail('c1');
    expect(first.spriteCount).toBe(8);
    expect(hasPickDetail('c1')).toBe(true);

    // 游戏里换成 B 包(3 张)、读了另一个存档、改了卡的描述
    db.sprites = pack('B', 3);
    db.lastChat = 'chatNew';
    db.description = '新描述';

    expect(await loadPickDetail('c1')).toBe(first);
    const fresh = await loadPickDetail('c1', { fresh: true });
    expect(fresh.spriteCount).toBe(3);
    expect(fresh.heads.map((h) => h.sprite.id)).toEqual(['B-0', 'B-1', 'B-2']);
    expect(fresh.card?.last_chat_id).toBe('chatNew');
    expect(fresh.card?.description).toBe('新描述');
    // 下次进来首帧画的就是新的
    expect(await loadPickDetail('c1')).toBe(fresh);
  });

  it('重拉时卡没读到(网络抖、后端在重启):还是给原来那份,不把画好的换成空的', async () => {
    db.sprites = pack('A', 2);
    const first = await loadPickDetail('c2');
    const { debugApi } = await import('../lib/api');
    const spy = vi.spyOn(debugApi, 'getCard').mockRejectedValueOnce(new Error('Failed to fetch'));
    expect(await loadPickDetail('c2', { fresh: true })).toBe(first);
    expect(spy).toHaveBeenCalledTimes(1);
    expect(hasPickDetail('c2')).toBe(true);
  });

  it('重拉时卡读到了、立绘列表或背景没拉到:立绘、张数、小头像、背景留原来的,卡内容换新的', async () => {
    db.sprites = pack('A', 3);
    db.bgPacks = ['bgp'];
    db.description = '旧描述';
    const first = await loadPickDetail('c3');
    expect(first.spriteCount).toBe(3);
    expect(first.bg).toContain('bgp-bg');

    db.description = '又改了';
    const { debugApi } = await import('../lib/api');
    vi.spyOn(debugApi, 'listCardSprites').mockRejectedValueOnce(new Error('Failed to fetch'));
    vi.spyOn(debugApi, 'getCardScenePacks').mockRejectedValueOnce(new Error('Failed to fetch'));
    const fresh = await loadPickDetail('c3', { fresh: true });
    expect(fresh.card?.description).toBe('又改了');
    expect(fresh.sprite?.id).toBe(first.sprite?.id);
    expect(fresh.spriteCount).toBe(3);
    expect(fresh.heads).toEqual(first.heads);
    expect(fresh.bg).toBe(first.bg);
    // 记进缓存的也是这份,下次进来首帧不是空的
    expect((await loadPickDetail('c3')).spriteCount).toBe(3);

    // 背景包里的素材列表没拉到也一样
    vi.spyOn(debugApi, 'listSceneAssets').mockRejectedValueOnce(new Error('Failed to fetch'));
    expect((await loadPickDetail('c3', { fresh: true })).bg).toBe(first.bg);
  });
});

describe('refreshPickDetails:选角页开着时一张张换上新的', () => {
  const run = (ids: string[], done: Set<string>, got: Map<string, PickDetail>, alive = () => true, first: string | null = null) =>
    refreshPickDetails(ids, { first, done, alive, apply: (id, d) => got.set(id, d) });

  it('这次进选角页每张卡只重拉一次:卡列表换了(没立绘的卡头像一张张下好)不从头再拉,只拉新冒出来的', async () => {
    db.sprites = pack('A', 2);
    db.bgPacks = [];
    for (const id of ['p1', 'p2', 'p3']) await loadPickDetail(id); // 开屏时预拉过
    db.sprites = pack('B', 1);
    db.fetched = [];
    const done = new Set<string>();
    const got = new Map<string, PickDetail>();
    await run(['p1', 'p2', 'p3'], done, got, () => true, 'p2');
    expect(db.fetched).toEqual(['p2', 'p1', 'p3']); // 选中的那位先拉
    expect(got.get('p1')?.spriteCount).toBe(1);
    // 三张卡的头像一张张下好:卡列表换了三次
    for (let i = 0; i < 3; i++) await run(['p1', 'p2', 'p3'], done, got, () => true, 'p2');
    expect(db.fetched).toHaveLength(3);
    // 选角页开着时导进来一张:只拉它
    await run(['p1', 'p2', 'p3', 'p4'], done, got, () => true, 'p2');
    expect(db.fetched).toEqual(['p2', 'p1', 'p3', 'p4']);
  });

  it('拉到一半卡列表又换了:路上那批不重发请求,换上的照样是新的', async () => {
    db.sprites = pack('A', 2);
    const ids = ['q1', 'q2', 'q3', 'q4', 'q5', 'q6'];
    for (const id of ids) await loadPickDetail(id);
    db.sprites = pack('B', 1);
    db.fetched = [];
    const done = new Set<string>();
    const got = new Map<string, PickDetail>();
    let alive1 = true;
    const run1 = run(ids, done, got, () => alive1);
    // 第一批四个还在路上,卡列表换了:上一趟作废,重来一趟
    alive1 = false;
    const run2 = run(ids, done, got);
    await Promise.all([run1, run2]);
    expect(db.fetched).toHaveLength(6);
    expect([...got.keys()].sort()).toEqual(ids);
    expect([...got.values()].every((d) => d.spriteCount === 1)).toBe(true);
  });

  it('这一趟里给某张卡导入了素材(forgetPickDetail)、或卡没读到:卡列表一换就再拉它', async () => {
    db.sprites = pack('A', 2);
    db.fetched = [];
    const done = new Set<string>();
    const got = new Map<string, PickDetail>();
    const { debugApi } = await import('../lib/api');
    vi.spyOn(debugApi, 'getCard').mockRejectedValueOnce(new Error('Failed to fetch'));
    await run(['r1', 'r2'], done, got);
    expect(got.get('r1')?.card).toBeNull();
    forgetPickDetail('r2');
    db.sprites = pack('C', 5);
    await run(['r1', 'r2'], done, got);
    expect(got.get('r1')?.spriteCount).toBe(5);
    expect(got.get('r2')?.spriteCount).toBe(5);
    // 再换一次卡列表:两张都换上过了,不再拉
    const before = db.fetched.length;
    await run(['r1', 'r2'], done, got);
    expect(db.fetched).toHaveLength(before);
  });
});
