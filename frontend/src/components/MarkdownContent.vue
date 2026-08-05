<template>
  <MarkdownRender
    v-if="normalizedContent"
    class="markdown-content"
    :content="normalizedContent"
    :is-dark="true"
    :final="true"
  />
</template>

<script setup>
import { computed } from 'vue';
import MarkdownRender from 'markstream-vue';
import { formatAnalysisMarkdown } from '../analysis-markdown';

const props = defineProps({
  content: { type: [String, Number], default: '' },
});

const normalizedContent = computed(() => formatAnalysisMarkdown(props.content));
</script>
