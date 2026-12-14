<script setup lang="ts">
import { computed, ref, watch } from 'vue';

interface Props {
  /**
   * @zh_CN 是否收起文本
   */
  collapsed?: boolean;
  /**
   * @zh_CN Logo 图片适应方式
   */
  fit?: 'contain' | 'cover' | 'fill' | 'none' | 'scale-down';
  /**
   * @zh_CN Logo 跳转地址
   */
  href?: string;
  /**
   * @zh_CN Logo 图片大小
   */
  logoSize?: number;
  /**
   * @zh_CN Logo 图标
   */
  src?: string;
  /**
   * @zh_CN 暗色主题 Logo 图标 (可选，若不设置则使用 src)
   */
  srcDark?: string;
  /**
   * @zh_CN Logo 文本
   */
  text: string;
  /**
   * @zh_CN Logo 主题
   */
  theme?: string;
}

defineOptions({
  name: 'VbenLogo',
});

const props = withDefaults(defineProps<Props>(), {
  collapsed: false,
  href: 'javascript:void 0',
  logoSize: 32,
  src: '',
  srcDark: '',
  theme: 'light',
  fit: 'cover',
});

const failed = ref<string[]>([]);
watch(
  () => [props.theme, props.srcDark, props.src],
  () => {
    failed.value = [];
  },
);

const logoSrc = computed(() =>
  [props.theme === 'dark' && props.srcDark, props.src].find(
    (url): url is string => !!url && !failed.value.includes(url),
  ),
);
function discardLogo(event: Event) {
  const src = (event.currentTarget as HTMLImageElement).getAttribute('src');
  if (src && src === logoSrc.value) failed.value.push(src);
}
</script>

<template>
  <div :class="theme" class="flex h-full items-center text-lg">
    <a
      :aria-label="text"
      :title="text"
      :class="$attrs.class"
      :href="href"
      class="flex h-full items-center gap-2 overflow-hidden px-3 text-lg leading-normal transition-all duration-500"
    >
      <img
        v-if="logoSrc"
        :key="logoSrc"
        :src="logoSrc"
        :height="logoSize"
        :width="logoSize"
        :style="{ objectFit: fit }"
        alt=""
        class="shrink-0"
        @error="discardLogo"
      />
      <template v-if="!collapsed || !logoSrc">
        <slot name="text">
          <span class="truncate text-nowrap font-semibold text-foreground">
            {{ text }}
          </span>
        </slot>
      </template>
    </a>
  </div>
</template>
