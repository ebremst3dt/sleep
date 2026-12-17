<script lang="ts">
	import { endOfDay, hasEnded, lastDay, latestDay, suggestedEnd } from '../lib/roles';
	import { session } from '../lib/session.svelte';

	interface Props {
		until: string | null; // null = there is no end
		of: string; // what it is a membership in, for a screen reader
		fixed?: boolean; // only shown
		optional?: boolean; // it can be saved without one
		onchange: (until: string | null) => void;
	}
	let { until, of, fixed = false, optional = false, onchange }: Props = $props();
	const latest = $derived(latestDay(session.latestEnd));
	// What is saved already can be later, from when the limit was another.
	const max = $derived(until !== null && lastDay(until) > latest ? lastDay(until) : latest);
</script>

{#if fixed}
	<span class="small muted">no end date</span>
{:else}
	<label class="small" class:ended={hasEnded(until) || (until === null && !optional)}>
		{hasEnded(until) ? 'ended' : 'until'}
		<input
			type="date"
			aria-label="Last day of {of}"
			title="Last day"
			required={!optional}
			{max}
			value={until === null ? '' : lastDay(until)}
			onchange={(event) => {
				const day = event.currentTarget.value;
				if (day || optional) onchange(day ? endOfDay(day) : null);
			}}
			onblur={(event) => {
				// Left empty: the date from before is back.
				if (event.currentTarget.value || optional) return;
				const before = until ?? suggestedEnd(session.latestEnd);
				event.currentTarget.value = lastDay(before);
				if (until === null) onchange(before);
			}}
		/>
	</label>
{/if}

<style>
	label {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		color: var(--text-dim);
		white-space: nowrap;
	}
	.ended {
		color: var(--warn);
	}
	input[type='date'] {
		padding: 0.1rem 0.35rem;
		font-size: 0.78rem;
	}
</style>
