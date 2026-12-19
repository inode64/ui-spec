(() => {
  'use strict';
  const tabs = Array.from(document.querySelectorAll('[role=tab]'));
  for (const tab of tabs)
    tab.addEventListener('click', () => {
      for (const other of tabs) {
        const on = other === tab;
        other.setAttribute('aria-selected', String(on));
        document.getElementById(other.getAttribute('aria-controls')).hidden = !on;
      }
    });

  const shipping = document.getElementById('shipping');
  const note = document.getElementById('pickup-note');
  const update = () => {
    note.hidden = shipping.value !== 'pickup';
  };
  shipping.addEventListener('change', update);
  update();
})();
