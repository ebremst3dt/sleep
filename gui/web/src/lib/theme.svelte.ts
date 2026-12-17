const THEME = 'pomegrant_theme';

class Theme {
	dark = $state(localStorage.getItem(THEME) !== 'light');

	constructor() {
		this.#show();
	}

	toggle() {
		this.dark = !this.dark;
		localStorage.setItem(THEME, this.dark ? 'dark' : 'light');
		this.#show();
	}

	#show() {
		document.documentElement.dataset.theme = this.dark ? 'dark' : 'light';
	}
}

export const theme = new Theme();
