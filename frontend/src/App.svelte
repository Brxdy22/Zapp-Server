<script>
  let status = $state('checking...');

  $effect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => (status = d.ok ? 'backend ok' : 'backend error'))
      .catch(() => (status = 'backend unreachable'));
  });
</script>

<main>
  <h1>zapp</h1>
  <p>{status}</p>
</main>

<style>
  :global(body) {
    margin: 0;
    font-family: system-ui, sans-serif;
    background: #111;
    color: #eee;
  }
  main {
    padding: 2rem;
  }
</style>
