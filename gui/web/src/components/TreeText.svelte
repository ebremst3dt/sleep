<script lang="ts">
	import { names } from '../lib/names.svelte';
	import { href } from '../lib/router.svelte';
	import { accessTree, describe, hasEnded, lastDay } from '../lib/roles';
	import type { Role } from '../lib/types';

	interface Props {
		roles: Role[];
		name: string; // the role at the top
		saved?: Role | null; // to point out what is different from it: see accessTree
	}
	let { roles, name, saved }: Props = $props();
	const lines = $derived(accessTree(roles, name, saved));
</script>

<!-- plain text, so that the browser's own search and copy work on it -->
<pre>{#each lines as line, index (index)}<span class="branch">{line.branch}</span><a
			title={describe(roles, line.name)}
			class:top={index === 0}
			class:removed={line.change === 'removed'}
			href={href('roles', line.name)}>{names.show(line.name)}{#if line.login}<span class="login-star">*</span>{/if}</a
		>{#if line.change}{' '}<span class="pill">changed</span>{/if}{#if line.until}<span class="branch">{` (${hasEnded(line.until) ? 'ended' : 'until'} ${lastDay(line.until)})`}</span>{/if}{'\n'}{/each}</pre>

<style>
	pre {
		margin: 0;
		font-family: var(--mono);
		font-size: 0.82rem;
		line-height: 1.45;
		overflow-x: auto;
	}
	.branch {
		color: var(--text-faint);
	}
	a {
		color: var(--text);
	}
	a.removed {
		color: var(--text-faint);
		text-decoration: line-through;
	}
	.pill {
		padding: 0.05rem 0.4rem;
		border-radius: 999px;
		background: var(--primary);
		color: #fff;
		font-family: var(--sans);
		font-size: 0.7rem;
		font-weight: 700;
	}
	a.top {
		color: var(--accent);
		font-weight: 700;
	}
</style>
