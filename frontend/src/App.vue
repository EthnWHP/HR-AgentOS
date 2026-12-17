<script setup lang="ts">
import MainLayout from './layouts/MainLayout.vue'
import { useSession } from './stores/session'

const session = useSession()
</script>

<template>
  <MainLayout v-if="session.username && !$route.meta.examShare && $route.path !== '/login'">
    <RouterView />
  </MainLayout>
  <main v-else><RouterView /></main>
</template>
