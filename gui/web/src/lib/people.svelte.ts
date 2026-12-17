// Who has logged in, and which roles are theirs. Someone who is not an admin only gets
// themselves.
import { getPeople } from './api';
import type { Person } from './types';

class People {
	all = $state.raw<Person[] | null>(null); // null = not loaded yet
	#load = 0;

	async load() {
		const load = ++this.#load;
		this.all = null;
		const found = await getPeople();
		// Not when another user was chosen in the meantime.
		if (load === this.#load) this.all = found;
	}

	async refresh() {
		const load = this.#load;
		const found = await getPeople();
		if (load === this.#load) this.all = found;
	}

	// Whose the role is.
	of(role: string): Person | undefined {
		return this.all?.find((person) => person.roles.some((own) => own.role === role));
	}
}

export const people = new People();
