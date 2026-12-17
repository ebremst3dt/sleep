// Who decides the members of which roles, without being an admin.
import { getGranters } from './api';
import type { Granter, ShownGranters } from './types';

class Granters {
	#found = $state.raw<ShownGranters | null>(null); // null = not loaded yet
	// The roles whose members the user decides now.
	readonly mine: string[] = $derived(this.#found?.mine ?? []);
	#load = 0;

	async load() {
		const load = ++this.#load;
		this.#found = null;
		const found = await getGranters();
		// Not when another user was chosen in the meantime.
		if (load === this.#load) this.#found = found;
	}

	async refresh() {
		const load = this.#load;
		const found = await getGranters();
		if (load === this.#load) this.#found = found;
	}

	// Who decides the members of the role.
	of(role: string): Granter[] {
		return this.#found?.granters.filter((each) => each.role === role) ?? [];
	}

	// What the members of are decided by the role.
	by(granter: string): Granter[] {
		return this.#found?.granters.filter((each) => each.granter === granter) ?? [];
	}
}

export const granters = new Granters();
