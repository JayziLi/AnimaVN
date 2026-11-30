import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { VNMenu } from './VNMenu';

const render = (leaving?: boolean) =>
  renderToStaticMarkup(
    <VNMenu page="log" onPage={() => {}} charName="星绘" chatName="夜路" onClose={() => {}} onTitle={() => {}} leaving={leaving}>
      <p>body</p>
    </VNMenu>,
  );

describe('VNMenu', () => {
  it('opens as a plain dialog', () => {
    expect(render()).not.toContain('leaving');
  });
  it('paper follows the theme (white by default)', () => {
    expect(render()).toContain('class="vn-menu av-day"');
  });
  it('gets the leaving class while it fades out', () => {
    expect(render(true)).toContain('class="vn-menu av-day leaving"');
  });
});

describe('VNMenu tab order', () => {
  const navOrder = (assetsBesideCard?: boolean) => {
    const html = renderToStaticMarkup(
      <VNMenu page="card" onPage={() => {}} charName="星绘" chatName="夜路" onClose={() => {}} onTitle={() => {}} assetsBesideCard={assetsBesideCard}>
        <p>body</p>
      </VNMenu>,
    );
    return [...html.matchAll(/<span class="vn-nav-zh">([^<]+)<\/span>/g)].map((m) => m[1]);
  };

  it('keeps 素材 with the settings group on a wide screen', () => {
    const order = navOrder();
    expect(order.indexOf('素材')).toBe(order.indexOf('模型') + 1);
  });

  it('puts 素材 right after 角色 on a phone, so it does not hide at the far right', () => {
    const order = navOrder(true);
    expect(order.slice(0, 3)).toEqual(['角色', '素材', '预设']);
    expect(order.filter((n) => n === '素材')).toHaveLength(1);
  });
});
