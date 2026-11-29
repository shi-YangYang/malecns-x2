import { $ } from '../../shared/dom.js';

export function mountCredits() {
  // Attribution is available by direct link; the exhibit itself has no navigation bar.
  const about = $('credits');
  function syncCredits() {
    if (location.hash !== '#credits') {
      if (about.open) about.close();
      return;
    }
    if (about.open) return;
    if (!$('creditText').hasChildNodes())
      $('creditText').innerHTML =
        '<p>中枢总览使用 MaleCNS 官方主要解剖分区的轮廓。区域内的神经元根据 <a href="https://male-cns.janelia.org/download/" target="_blank" rel="noopener">MaleCNS v1.0</a> 的神经元位置、连接和对应编号的三维骨架绘制。展台简化并着色了轮廓和骨架，保留原标本的相对位置。</p>' +
        '<p>数据来自 HHMI Janelia FlyEM、剑桥大学、MRC 分子生物学实验室、Google Research 及合作者，采用 <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC BY 4.0</a> 许可。</p>';
    about.showModal();
  }
  window.addEventListener('hashchange', syncCredits);
  about.addEventListener('close', () => {
    if (!about.open && location.hash === '#credits')
      history.replaceState(history.state, '', location.pathname + location.search);
  });
  syncCredits();
  $('closeCredits').addEventListener('click', () => about.close());
  about.addEventListener('click', (e) => {
    if (e.target === about) about.close();
  });
}
