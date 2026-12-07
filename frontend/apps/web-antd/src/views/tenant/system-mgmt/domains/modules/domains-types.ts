/**
 * 企业端域名管理 - 类型定义 / Tenant domain types
 */
import type { TenantDomainInfo } from '#/types/domain';

export type {
  DomainType,
  SslStatus,
  SslType,
  TenantDomainInfo,
  VerificationStatus,
} from '#/types/domain';

/** 域名详情抽屉数据 / Domain detail drawer data */
export interface DomainDetailData {
  domainId: number;
}

/** DNS 引导弹窗数据 / DNS guide modal data */
export interface DnsGuideData {
  domain: string;
  domainId: number;
  verificationInfo?: TenantDomainInfo['verificationInfo'];
  verificationToken?: null | string;
  cnameTarget?: string;
}
