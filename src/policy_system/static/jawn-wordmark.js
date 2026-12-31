/*
 * Adapted for this product from Nash0984/rules-jawn/rule-browser/jawn-wordmark.js.
 * Changes: bundled as a local asset and displayed only when enabled in area branding settings.
 * Licensed under Apache-2.0; see LICENSES/Apache-2.0.txt.
 */
const SLANG = 'Jawn is Philadelphia slang for \u201Cthing.\u201D';
const FAMILY = 'is one of the JAWN (Joint Access Welfare Network) family of benefit and tax products.';
let lastId = 0;

class JawnWordmark extends HTMLElement {
  static observedAttributes = ['name', 'href'];

  #built = false;
  #stop = null;

  connectedCallback() {
    this.#render();
    this.#built = true;
    this.#stop = new AbortController();
    this.#listen(this.#stop.signal);
  }

  disconnectedCallback() {
    this.#stop?.abort();
    this.#stop = null;
    this.#built = false;
  }

  attributeChangedCallback() {
    if (this.#built) this.#render();
  }

  #render() {
    const name = (this.getAttribute('name') ?? '').trim();
    const href = this.getAttribute('href');
    const noteId = this.noteId ?? (this.noteId = `jawn-note-${++lastId}`);
    const root = document.createElement('span');
    root.className = 'jawn-wordmark';
    const product = document.createElement(href ? 'a' : 'span');
    product.className = 'jawn-wordmark__name';
    if (href) product.setAttribute('href', href);
    product.textContent = name.toUpperCase();
    const jawn = document.createElement('span');
    jawn.className = 'jawn-wordmark__jawn';
    const word = document.createElement('button');
    word.type = 'button';
    word.className = 'jawn-wordmark__word';
    word.setAttribute('aria-describedby', noteId);
    word.setAttribute('aria-expanded', 'false');
    word.textContent = 'JAWN';
    const note = document.createElement('span');
    note.id = noteId;
    note.className = 'jawn-wordmark__note';
    note.setAttribute('role', 'tooltip');
    note.textContent = `${SLANG} ${name ? `${name} ` : ''}Jawn ${FAMILY}`;
    jawn.append(word, note);
    root.append(product, ' ', jawn);
    this.replaceChildren(root);
  }

  #listen(signal) {
    const jawn = () => this.querySelector('.jawn-wordmark__jawn');
    const word = () => this.querySelector('.jawn-wordmark__word');
    const setOpen = (open) => {
      jawn()?.classList.toggle('jawn-wordmark__jawn--open', open);
      word()?.setAttribute('aria-expanded', String(open));
    };
    const isOpen = () => jawn()?.classList.contains('jawn-wordmark__jawn--open') ?? false;
    this.addEventListener('click', (event) => {
      if (!event.target.closest?.('.jawn-wordmark__word')) return;
      jawn()?.classList.remove('jawn-wordmark__jawn--dismissed');
      setOpen(!isOpen());
    }, { signal });
    this.addEventListener('mouseleave', () => {
      setOpen(false);
      jawn()?.classList.remove('jawn-wordmark__jawn--dismissed');
    }, { signal });
    this.addEventListener('focusin', () => {
      jawn()?.classList.remove('jawn-wordmark__jawn--dismissed');
    }, { signal });
    document.addEventListener('click', (event) => {
      if (!this.contains(event.target)) setOpen(false);
    }, { signal });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      jawn()?.classList.add('jawn-wordmark__jawn--dismissed');
      setOpen(false);
      word()?.blur();
    }, { signal });
  }
}

if (typeof customElements !== 'undefined' && !customElements.get('jawn-wordmark')) {
  customElements.define('jawn-wordmark', JawnWordmark);
}

export { JawnWordmark };
