// The clusters of the platform. A role's name starts with a prefix that only its cluster
// has, such as slp_local_dev_, so the name alone says which one it is in.
import { onRoles, router } from './router.svelte';
import type { Cluster, Platform } from './types';

class Clusters {
	#found = $state.raw<Platform['clusters']>([]);
	readonly all: Cluster[] = $derived(this.#found.map(({ cluster }) => cluster));
	readonly many = $derived(this.#found.length > 1);
	// The one that the list of roles is filtered to. '' = every cluster.
	only = $state('');

	learn(platform: Platform) {
		this.#found = platform.clusters;
	}

	// undefined: no cluster has a role with such a name.
	of(role: string): Cluster | undefined {
		return this.#found.find(({ role_prefix }) => role.startsWith(role_prefix))?.cluster;
	}

	get prefixes() {
		return this.#found.map(({ cluster, role_prefix }) => ({
			cluster: cluster.name,
			prefix: role_prefix
		}));
	}

	prefixOf(cluster: string): string {
		return this.prefixes.find((each) => each.cluster === cluster)?.prefix ?? '';
	}

	// Whether the page can show roles of more than one.
	get mixed(): boolean {
		return this.many && !(onRoles() && this.only);
	}
}

export const clusters = new Clusters();
