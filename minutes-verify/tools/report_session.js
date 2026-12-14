'use strict';
(() => {
  const data = JSON.parse(document.getElementById('report-data').textContent);
  const frames = data.frames;
  const slider = document.getElementById('frame');
  const status = document.getElementById('frame-status');
  const fixed = document.getElementById('fixed-body');
  const tail = document.getElementById('tail-body');
  slider.max = frames.length - 1;
  slider.value = frames.length - 1;
  function show() {
    const index = Number(slider.value), frame = frames[index];
    // HTML was rendered and escaped by the local packaging tool, not by the model.
    fixed.innerHTML = frame.fixed_html;
    tail.innerHTML = frame.tail_html;
    status.textContent = `${index + 1}/${frames.length} · ${frame.status} · 提取 ${frame.extracted} / 成稿 ${frame.rendered} · 调用 ${frame.calls} · revision ${frame.revision}`;
  }
  slider.addEventListener('input', show);
  document.getElementById('previous-frame').addEventListener('click', () => {
    slider.value = Math.max(0, Number(slider.value) - 1); show();
  });
  document.getElementById('next-frame').addEventListener('click', () => {
    slider.value = Math.min(frames.length - 1, Number(slider.value) + 1); show();
  });
  show();
})();
