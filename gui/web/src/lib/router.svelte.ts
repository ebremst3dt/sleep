// The page is in the address: #/roles/<role>, #/new, or one of the others here. The cart is
// checked out at #/cart.
const VIEWS = ['roles', 'new', 'requests', 'people', 'audit', 'admin', 'cart'] as const;
export type View = (typeof VIEWS)[number];

class Router {
	view = $state<View>('roles');
	role = $state('');
	// Set while there is an edit that is not saved.
	unsaved = false;
	#hash = '';

	constructor() {
		addEventListener('hashchange', () => this.#read());
		addEventListener('beforeunload', (event) => {
			if (this.unsaved) event.preventDefault();
		});
		this.#read();
	}

	#read() {
		if (location.hash === this.#hash) return;
		if (this.unsaved && !confirm('Leave without saving your changes?')) {
			history.pushState(null, '', this.#hash);
			return;
		}
		this.unsaved = false;
		this.#hash = location.hash;
		const parts = location.hash.replace(/^#\/?/, '').split('/').map(decode);
		// An older link has the name of the cluster first.
		const from = VIEWS.some((each) => each === parts[0]) ? 0 : 1;
		const [view = '', role = ''] = parts.slice(from);
		this.view = VIEWS.find((each) => each === view) ?? 'roles';
		// The other tabs keep the chosen role, for the way back.
		if (this.view === 'roles' || this.view === 'new') this.role = this.view === 'new' ? '' : role;
	}
}

function decode(part: string): string {
	try {
		return decodeURIComponent(part);
	} catch {
		return part;
	}
}

export const href = (view: View, role = '') =>
	`#/${view}${role ? `/${encodeURIComponent(role)}` : ''}`;

export const router = new Router();

export const go = (view: View, role = '') => {
	location.hash = href(view, role);
};

export const onRoles = () => router.view === 'roles' || router.view === 'new';

// The tabs at the top, from left to right.
export const tabsFor = (admin: boolean): View[] =>
	admin ? ['roles', 'requests', 'people', 'audit', 'admin'] : ['roles', 'requests', 'audit'];

export const openTab = (tabs: View[], step: 1 | -1) => {
	// The cart is not a tab: from it, the first or the last one is next.
	const at = onRoles() ? 0 : router.view === 'cart' && step < 0 ? 0 : tabs.indexOf(router.view);
	const to = tabs[(at + step + tabs.length) % tabs.length] ?? 'roles';
	go(to, to === 'roles' ? router.role : '');
};
