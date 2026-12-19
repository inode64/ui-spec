(() => {
  'use strict';
  const amount = document.getElementById('amount');
  const discount = document.getElementById('discount');
  const total = document.getElementById('total');
  const pay = document.getElementById('pay');
  const empty = document.getElementById('empty-note');

  function update() {
    const value = Number(amount.value) || 0;
    const percent = Number(discount.value) || 0;
    total.value = (value * (1 - percent / 100)).toFixed(2);
    pay.hidden = value === 0;
    empty.hidden = value !== 0;
    pay.disabled = percent > 50;
  }

  amount.addEventListener('input', update);
  discount.addEventListener('input', update);
  document.getElementById('checkout').addEventListener('submit', event => event.preventDefault());
  update();
  if (document.currentScript.hasAttribute('data-inspect')) window.UISpec.open();
})();
