import type { StorageDriverInfo } from '#/types/storage';

import { ref } from 'vue';

import { getTenantStorageDriversApi } from '#/api/tenant/configs';

export function useTenantStorageDriverCatalog() {
  const drivers = ref<StorageDriverInfo[]>([]);
  const catalogLoading = ref(false);
  const catalogResult = ref<'failed' | 'loaded'>();

  async function loadDrivers() {
    if (catalogLoading.value) return;
    catalogLoading.value = true;
    try {
      drivers.value = await getTenantStorageDriversApi({
        showCodeMessage: false,
        showErrorMessage: false,
      });
      catalogResult.value = 'loaded';
    } catch {
      catalogResult.value = 'failed';
    } finally {
      catalogLoading.value = false;
    }
  }

  return { catalogLoading, catalogResult, drivers, loadDrivers };
}
