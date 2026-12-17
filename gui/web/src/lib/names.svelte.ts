import { clusters } from './clusters.svelte';

// A role has two names. The cluster name is the one in PostgreSQL, such as
// slp_local_dev_human_alice. The app name leaves out what is the same for every role on
// the page: local_human_alice, or human_alice where all are in one cluster. The app name
// is what is shown, with the other one when the mouse is over it; everything else in the
// code uses the cluster name.

// PostgreSQL cuts a name off after this many bytes, so a longer one is refused. Every
// character that a name can have is one byte.
export const LONGEST_NAME = 63;

export const names = {
	// A name that has no cluster's prefix is shown as it is.
	show(name: string, withCluster = clusters.mixed): string {
		const cluster = clusters.of(name);
		return (cluster && withCluster ? `${cluster.name}_` : '') + names.short(name);
	},

	// A text with names in it.
	showIn(text: string, withCluster = clusters.mixed): string {
		return clusters.prefixes.reduce(
			(now, { cluster, prefix }) => now.replaceAll(prefix, withCluster ? `${cluster}_` : ''),
			text
		);
	},

	// Without the cluster too.
	short(name: string): string {
		const cluster = clusters.of(name);
		return cluster ? name.slice(clusters.prefixOf(cluster.name).length) : name;
	}
};
