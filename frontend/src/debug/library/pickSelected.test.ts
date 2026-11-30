/**
 * 素材管理页中间显示哪个包(pickSelected):刚打开、没在左栏点过时显示排第一的那个;之后列表重排(删了差分变小、
 * 改了名、绑了卡被筛选掉)也接着显示它,不能自己跳到另一个包 —— 不然接着点「删除差分」会删到别的包里。
 */
import { describe, expect, it } from 'vitest';
import { filterItems, pickSelected, sortItems, type LibraryItem } from './libraryModel';

const item = (id: string, name: string, bytes: number, cardIds: string[] = []): LibraryItem => ({
  id,
  name,
  count: 1,
  bytes,
  card_ids: cardIds,
  cover_sha: null,
  content_key: null,
  import_job_id: null,
  created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z',
});

/** 照 AssetLibrary 的算法:先筛再排 */
const visibleOf = (all: LibraryItem[], filter: 'all' | 'unbound', by: 'size' | 'name') =>
  sortItems(filterItems(all, filter, '', { cardNames: new Map(), labels: new Map(), activeCardId: null }), by);

describe('pickSelected:素材管理页中间显示哪个包', () => {
  it('刚打开、没点过左栏:显示排第一的', () => {
    const all = [item('whale', '鲸鱼娘 · 女仆', 18e6), item('keqing', '刻晴 · 玉衡星', 21e6)];
    expect(pickSelected(null, undefined, all, visibleOf(all, 'all', 'size'))?.id).toBe('keqing');
  });

  it('没点过左栏,删差分以后它变小、排到第二:还是显示它', () => {
    const after = [item('whale', '鲸鱼娘 · 女仆', 18e6), item('keqing', '刻晴 · 玉衡星', 17e6)];
    expect(pickSelected(null, 'keqing', after, visibleOf(after, 'all', 'size'))?.id).toBe('keqing');
  });

  it('声音改了名、按名字排到后面:还是显示它', () => {
    const after = [item('v1', 'Z声音', 0), item('v2', 'B声音', 0)];
    expect(pickSelected(null, 'v1', after, visibleOf(after, 'all', 'name'))?.id).toBe('v1');
  });

  it('「未绑定」筛选下给它绑了卡、它从列表里没了:还是显示它', () => {
    const after = [item('v1', 'A声音', 0, ['card1']), item('v2', 'B声音', 0)];
    expect(pickSelected(null, 'v1', after, visibleOf(after, 'unbound', 'name'))?.id).toBe('v1');
  });

  it('上次显示的那个删掉了:回到排第一的', () => {
    const after = [item('whale', '鲸鱼娘 · 女仆', 18e6)];
    expect(pickSelected(null, 'keqing', after, visibleOf(after, 'all', 'size'))?.id).toBe('whale');
  });

  it('点过左栏(路由里有 id):用它,被筛选掉了也用它', () => {
    const all = [item('v1', 'A声音', 0, ['card1']), item('v2', 'B声音', 0)];
    expect(pickSelected('v1', 'v2', all, visibleOf(all, 'unbound', 'name'))?.id).toBe('v1');
  });

  it('列表还没读到 / 一个都没有:null', () => {
    expect(pickSelected(null, 'keqing', null, [])).toBeNull();
    expect(pickSelected(null, undefined, [], [])).toBeNull();
  });
});
