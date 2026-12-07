/**
 * Tenant domain management - type definitions
 * 企业域名管理 - 类型定义
 */
import type { TenantDomainInfo } from '#/types/domain';

export type {
  DomainType,
  SslStatus,
  SslType,
  TenantDomainInfo,
  VerificationStatus,
} from '#/types/domain';

/** Domain modal open data / 域名弹窗打开数据 */
export interface DomainModalData {
  tenantId: number;
  tenantName: string;
  tenantCode: string;
}

/** Domain detail drawer data / 域名详情抽屉数据 */
export interface DomainDetailData {
  domainId: number;
  tenantId: number;
}

/** DNS guide modal data / DNS 引导弹窗数据 */
export interface DnsGuideData {
  domain: string;
  tenantId: number;
  domainId: number;
  verificationInfo?: TenantDomainInfo['verificationInfo'];
  verificationToken?: null | string;
  cnameTarget?: string;
}
