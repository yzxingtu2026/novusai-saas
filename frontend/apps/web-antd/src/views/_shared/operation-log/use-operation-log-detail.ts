import { onBeforeUnmount, ref } from 'vue';

import { useVbenDrawer } from '@vben/common-ui';

export function useOperationLogDetail<T>(
  loadDetail: (id: number) => Promise<T>,
) {
  const detail = ref<null | T>(null);
  const loading = ref(false);
  let requestId = 0;

  const [Drawer, drawerApi] = useVbenDrawer({
    onOpenChange(isOpen) {
      const currentRequest = ++requestId;
      detail.value = null;
      loading.value = false;
      if (!isOpen) return;

      const id = drawerApi.getData<{ id?: number }>()?.id;
      if (typeof id !== 'number') return;

      loading.value = true;
      void loadDetail(id)
        .then((value) => {
          if (currentRequest === requestId) detail.value = value;
        })
        .catch(() => {
          if (currentRequest === requestId) detail.value = null;
        })
        .finally(() => {
          if (currentRequest === requestId) loading.value = false;
        });
    },
  });

  onBeforeUnmount(() => {
    requestId++;
    detail.value = null;
    loading.value = false;
  });

  return { Drawer, detail, loading };
}
