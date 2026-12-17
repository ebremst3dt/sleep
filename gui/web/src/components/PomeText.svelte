<script lang="ts">
	let { text }: { text: string } = $props();

	// A value in quotes, what follows a #, a flag, or anything else.
	const PART = /("(?:[^"\\]|\\.)*"?)|((?<=^|\s)#.*)|((?<=^|\s)-[^\s"]+)|[^\s"]+|\s+/gm;
	const parts = $derived(
		[...text.matchAll(PART)].map(([part, quoted, comment, flag]) => ({
			part,
			kind: comment ? 'comment' : flag ? (flag === '--cluster' ? 'cluster' : 'flag') : quoted ? 'quoted' : ''
		}))
	);
</script>

<pre>{#each parts as { part, kind }, index (index)}{#if kind}<span class={kind}>{part}</span
			>{:else}{part}{/if}{/each}</pre>

<style>
	pre {
		margin: 0;
		padding: 0.75rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--bg);
		font-family: var(--mono);
		font-size: 0.82rem;
		line-height: 1.5;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.comment {
		color: var(--text-faint);
	}
	.flag,
	.cluster {
		color: var(--accent);
	}
	.cluster {
		font-weight: 700;
	}
	.quoted {
		color: var(--text-dim);
	}
</style>
