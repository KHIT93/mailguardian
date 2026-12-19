<script setup>
    const { errorMessage } = defineProps(['errorMessage'])

</script>

<template>
    <UModal :overlay="true" title="Application Error" description="Details of the current error message">
        <template #body>
            {{ errorMessage }}
        </template>
    </UModal>
</template>