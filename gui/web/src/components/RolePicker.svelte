<script lang="ts">
	import { names } from '../lib/names.svelte';

	// Type to search, then pick with the mouse or with the arrow keys and Enter.
	interface Props {
		label?: string;
		options: string[];
		onpick: (name: string) => void;
		inline?: boolean; // the choices make room for themselves, instead of lying on top
	}
	let { label = 'Add a parent role', options, onpick, inline = false }: Props = $props();
	const id = $props.id(); // a page can have several

	let query = $state('');
	let open = $state(false);
	let active = $state(0);
	const matches = $derived(
		options.filter((name) =>
			names.show(name).includes(names.showIn(query.trim().toLowerCase()))
		)
	);

	function pick(name: string) {
		onpick(name);
		query = '';
		active = 0;
		open = false;
	}

	function onkeydown(event: KeyboardEvent) {
		if (event.key === 'ArrowDown' && !open) open = true;
		else if (event.key === 'ArrowDown') active = Math.min(active + 1, matches.length - 1);
		else if (event.key === 'ArrowUp') active = Math.max(active - 1, 0);
		else if (event.key === 'Escape' && open) open = false;
		else if (event.key === 'Enter') {
			const match = matches[active];
			if (open && match) pick(match);
		} else return;
		event.preventDefault();
		document.getElementById(`${id}-${active}`)?.scrollIntoView({ block: 'nearest' });
	}
</script>

<div class="picker">
	<input
		type="text"
		role="combobox"
		aria-label={label}
		aria-expanded={open}
		aria-controls="{id}-list"
		aria-activedescendant={open && matches.length ? `${id}-${active}` : undefined}
		placeholder="{label}…"
		bind:value={query}
		oninput={() => {
			open = true;
			active = 0;
		}}
		onfocus={() => (open = true)}
		onclick={() => (open = true)}
		onblur={() => (open = false)}
		{onkeydown}
	/>
	{#if open}
		<div
			class="list"
			class:inline
			id="{id}-list"
			role="listbox"
			aria-label="Roles"
			{@attach (list) => {
				if (inline) list.scrollIntoView({ block: 'nearest' });
			}}
		>
			{#each matches as name, index (name)}
				<!-- mousedown: a click would come after the input has closed the list -->
				<div
					id="{id}-{index}"
					class="item mono"
					class:active={index === active}
					role="option"
					tabindex="-1"
					title={name}
					aria-selected={index === active}
					onmousedown={(event) => {
						event.preventDefault();
						pick(name);
					}}
				>
					{names.show(name)}
				</div>
			{:else}
				<div class="item muted">No role to add</div>
			{/each}
		</div>
	{/if}
</div>

<style>
	.picker {
		position: relative;
	}
	input {
		width: 100%;
	}
	.list {
		position: absolute;
		top: calc(100% + 4px);
		left: 0;
		right: 0;
		z-index: 10;
		max-height: 16rem;
		overflow-y: auto;
		border: 1px solid var(--border-strong);
		border-radius: 8px;
		background: var(--bg-elev-2);
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
	}
	.list.inline {
		position: static;
		max-height: 10rem;
		margin-top: 4px;
		box-shadow: none;
	}
	.item {
		padding: 0.4rem 0.6rem;
		cursor: pointer;
		overflow-wrap: anywhere;
	}
	.item.active,
	.item:hover {
		background: var(--bg-elev);
	}
</style>
