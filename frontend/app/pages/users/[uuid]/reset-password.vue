<script setup>
    import ApplicationErrorCard from '~/components/ApplicationErrorCard.vue'
import MainLayout from '~/components/MainLayout.vue'
    import { changePasswordSchema } from '~/schemas/account.ts'
    const { uuid } = useRoute().params
    const pageTitle = computed(() =>  `Reset User Password (${uuid})`)

    const { $backend } = useNuxtApp()
    const toast = useToast()
    const overlay = useOverlay()

    // const errorModal = overlay.create(ApplicationErrorCard, {
    //     props: {
    //         errorMessage: null
    //     }
    // })

    const loading = ref(false)

    const form = useTemplateRef('form')

    const state = ref({
        current_password: '',
        password: '',
        confirm_password: '',
        terminate_sessions: false
    })

    async function onSubmit(event) {
        loading.value = true
        // form.value.clear()
        try {
            await $backend(`/users/${uuid}/password/change`, {
                method: 'POST',
                body: {
                    password: state.value.password,
                    confirm_password: state.value.confirm_password,
                    terminate_sessions: state.value.terminate_sessions
                }
            })
            toast.add({
                title: 'Password changed',
                description: `Password for ${uuid} has been changed`,
                timeout: 3000,
                icon: 'i-heroicons-check-circle-solid',
                color: 'success'
            })
            navigateTo('/users')
        } catch(error) {
            console.log(error.statusCode)
            console.log(error.data)
            if (error.statusCode == 422) {
                Object.keys(error.data.errors).forEach(item => {
                    form.value?.setErrors([
                        {
                            name: item,
                            message: error.data.errors[item]
                        }
                    ])
                })
            }
            else {
                const errorModal = overlay.create(ApplicationErrorCard, {
                    props: {
                        errorMessage: error.data.detail
                    }
                })
                
                const modal = errorModal.open()
                await modal.result
                state.value.password = ''
                state.value.confirm_password = ''
            }
        }
        finally {
            loading.value = false
        }
    }
</script>

<template>
    <MainLayout :page-title="pageTitle">
        <UForm :schema="changePasswordSchema" ref="form" :state="state" @submit="onSubmit">
            <UCard>
                <UFormField
                    name="password"
                    label="New password"
                    description="Enter the new password for the user"
                    required
                    >
                    <UInput
                        v-model="state.password"
                        id="password"
                        type="password"
                        autocomplete="new-password"
                        placeholder="New password"
                        required
                        size="md"
                    />
                </UFormField>
                <USeparator class="my-2" />
                <UFormField
                    name="confirm_password"
                    label="Confirm password"
                    description="Repeat the new password"
                    required
                    >
                    <UInput
                        v-model="state.confirm_password"
                        id="confirm_password"
                        type="password"
                        autocomplete="off"
                        placeholder="Confirm new password"
                        required
                        size="md"
                    />
                </UFormField>
                <USeparator class="my-2" />
                <UFormField
                    name="terminate_sessions"
                    label="Log out of all sessions"
                    description="Check this to log the user out everywhere"
                    class="grid grid-cols-2 gap-2 items-center"
                    >
                    <USwitch
                        v-model="state.terminate_sessions"
                        id="terminate_sessions"
                    />
                </UFormField>
                <template #footer>
                    <div class="flex flex-row-reverse">
                        <UButton :loading="loading" type="submit">
                            Change password
                        </UButton>
                    </div>
                </template>
            </UCard>
        </UForm>
    </MainLayout>
</template>