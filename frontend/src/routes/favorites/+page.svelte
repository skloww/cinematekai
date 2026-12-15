<script>
  /* Die frühere Favoriten-Seite heißt jetzt "Bewerten" (/bewerten). Alte
     Lesezeichen landen dort; die Favoriten selbst stehen unter "Meine
     Bewertungen". */
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';

  onMount(() => { goto('/bewerten', { replaceState: true }); });
</script>
