<script lang="ts">
	import { names } from '../lib/names.svelte';
	import { hasEnded, lastDay } from '../lib/roles';
	import { href } from '../lib/router.svelte';
	import type { Change } from '../lib/types';

	let { change }: { change: Change } = $props();
	const past = $derived(change.status === 'approved');
</script>

{#snippet role(name: string)}
	<a class="mono" title={name} href={href('roles', name)}>{names.show(name, false)}</a>
{/snippet}

<span class="text">
	<span class="badge" title="The cluster that this change is in">{change.cluster}</span>
	{#if change.kind === 'create'}
		new role {@render role(change.role)}, which {change.login ? 'can' : 'cannot'} log in{change.create_catalog ? ', and can create catalogs' : ''}
	{:else if change.kind === 'join' && change.parent}
		{@render role(change.role)} gets {@render role(change.parent)}
		{#if change.until}
			<span class:late={!past && hasEnded(change.until)}>until {lastDay(change.until)}</span>
		{/if}
	{:else if change.parent}
		{@render role(change.role)} loses {@render role(change.parent)}
	{/if}
</span>

<style>
	.text {
		overflow-wrap: anywhere;
		font-size: 0.9rem;
	}
	.badge {
		margin-right: 0.4rem;
	}
	.late {
		color: var(--warn);
	}
</style>
