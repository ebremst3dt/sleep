<script lang="ts">
	import { untrack } from 'svelte';
	import ChangeText from './ChangeText.svelte';
	import PomeEditor from './PomeEditor.svelte';
	import { addPomeToCart, checkPomeForCart } from '../lib/api';
	import { inbox } from '../lib/inbox.svelte';
	import { keys } from '../lib/keys.svelte';
	import { names } from '../lib/names.svelte';
	import { href, router } from '../lib/router.svelte';
	import { DONE_SHOWN, text } from '../lib/session.svelte';
	import type { CartChanges } from '../lib/types';

	interface Props {
		start?: string; // what is written from the start
		rows?: number;
		focused?: boolean;
	}
	let { start = '', rows = 6, focused = false }: Props = $props();

	// What was written and not added is still there the next time. What it starts with
	// follows the role that is open, until something is written.
	$effect.pre(() => {
		const now = start;
		untrack(() => (inbox.written ||= now));
		return () => {
			if (inbox.written === now) inbox.written = '';
		};
	});
	const started = $derived(inbox.written !== start);
	let busy = $state(false);
	let error = $state('');
	let done = $state(false);
	$effect(() => {
		if (!done) return;
		const timer = setTimeout(() => (done = false), DONE_SHOWN);
		return () => clearTimeout(timer);
	});
	let answer = $state.raw<CartChanges | null>(null);

	const nothingToAdd = $derived(!!answer && (answer.problems.length > 0 || !answer.changes.length));

	async function add() {
		busy = true;
		error = '';
		done = false;
		try {
			const { cart, problems } = await addPomeToCart(inbox.written);
			inbox.cart = cart;
			if (problems.length) {
				answer = { changes: [], problems };
			} else {
				inbox.added++;
				inbox.written = start;
				done = true;
			}
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		busy = false;
	}
</script>

<div class="write">
	<PomeEditor
		label="What to ask for, in Pome notation"
		placeholder={'--cluster local\n--role human_alice\n  --read warehouse_raw:2027-06-30'}
		{rows}
		{focused}
		check={checkPomeForCart}
		bind:written={inbox.written}
		bind:answer
	/>
	{#if error}<p class="notice warn" role="alert">{error}</p>{/if}
	{#if started && answer && !answer.problems.length}
		{#if answer.changes.length}
			<ul aria-label="What it asks for">
				{#each answer.changes as change, index (index)}<li><ChangeText {change} /></li>{/each}
			</ul>
		{:else}
			<p class="muted small">This asks for nothing that the roles do not have already.</p>
		{/if}
	{/if}
	<div class="row">
		<button class="primary" disabled={busy || !inbox.written.trim() || nothingToAdd} onclick={add}
			>Add to cart</button
		>
		<button class="link" onclick={() => (keys.guideOpen = true)}>Pome notation</button>
		{#if done && !started}
			<span class="muted small" role="status"
				>Added to cart.
				{#if router.view !== 'cart'}<a href={href('cart')}>Checkout →</a>{/if}</span
			>
		{/if}
	</div>
</div>

<style>
	.write {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	p {
		margin: 0;
	}
	ul {
		margin: 0;
		padding-left: 1.2rem;
		overflow-wrap: anywhere;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.link {
		border: 0;
		background: none;
		color: var(--accent);
	}
	.link:hover {
		text-decoration: underline;
	}
</style>
