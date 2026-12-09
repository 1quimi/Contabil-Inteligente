
// Lista de CNAEs do simulador (portada do simulador do usuário). CNAEs fora dela: anexo e presunção informados na tela.
import type { Cnae } from "./types";

const CNAE_DATABASE: Cnae[] = [
  // --- SEÇÃO C: INDÚSTRIAS DE TRANSFORMAÇÃO ---
  { code: '10.91-1', description: 'Fabricação de produtos de panificação', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '10.91-1-01', description: 'Fabricação de pães e roscas', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '10.91-1-02', description: 'Fabricação de produtos de padaria e confeitaria com predominância de produção própria', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  
  { code: '13.40-5', description: 'Acabamentos em fios, tecidos e artefatos têxteis', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '13.40-5-01', description: 'Estamparia e texturização em fios, tecidos, artefatos têxteis e peças do vestuário', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  
  { code: '14.12-6', description: 'Confecção de peças de vestuário, exceto roupas íntimas', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '14.12-6-01', description: 'Confecção de peças de vestuário, exceto roupas íntimas e as confeccionadas sob medida', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  
  { code: '18.13-0', description: 'Impressão de material para outros usos', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '18.13-0-01', description: 'Impressão de material para uso publicitário', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '18.13-0-99', description: 'Impressão de material para outros usos', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },

  { code: '25.11-0', description: 'Fabricação de estruturas metálicas', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '25.11-0-00', description: 'Fabricação de estruturas metálicas', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  
  { code: '25.39-0', description: 'Serviços de usinagem, tratamento e revestimento em metais', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '25.39-0-01', description: 'Serviços de usinagem, tornearia e solda', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },

  { code: '31.01-2', description: 'Fabricação de móveis com predominância de madeira', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '31.01-2-00', description: 'Fabricação de móveis com predominância de madeira', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },

  { code: '32.50-7', description: 'Fabricação de instrumentos e materiais para uso médico e odontológico e de artigos ópticos', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },
  { code: '32.50-7-07', description: 'Fabricação de artigos ópticos', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'II', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'industry' },

  // --- SEÇÃO G: COMÉRCIO; REPARAÇÃO DE VEÍCULOS AUTOMOTORES E MOTOCICLETAS ---
  { code: '45.30-7', description: 'Comércio de peças e acessórios para veículos automotores', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '45.30-7-03', description: 'Comércio a varejo de peças e acessórios novos para veículos automotores', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.11-3', description: 'Comércio varejista de mercadorias em geral, com predominância de produtos alimentícios', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.11-3-02', description: 'Supermercados', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.12-1', description: 'Comércio varejista de mercadorias em geral, com predominância de produtos alimentícios - minimercados, mercearias e armazéns', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.12-1-00', description: 'Minimercados, mercearias e armazéns', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },

  { code: '47.44-0', description: 'Comércio varejista de ferragens, madeira e materiais de construção', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.44-0-99', description: 'Comércio varejista de materiais de construção em geral', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.51-2', description: 'Comércio varejista especializado de equipamentos e suprimentos de informática', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.51-2-01', description: 'Comércio varejista especializado de equipamentos e suprimentos de informática', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.53-9', description: 'Comércio varejista especializado de eletrodomésticos e equipamentos de áudio e vídeo', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.53-9-00', description: 'Comércio varejista especializado de eletrodomésticos e equipamentos de áudio e vídeo', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.61-0', description: 'Comércio varejista de livros, jornais, revistas e papelaria', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.61-0-03', description: 'Comércio varejista de artigos de papelaria', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.72-5', description: 'Comércio varejista de cosméticos, produtos de perfumaria e de higiene pessoal', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.72-5-00', description: 'Comércio varejista de cosméticos, produtos de perfumaria e de higiene pessoal', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  
  { code: '47.81-4', description: 'Comércio varejista de artigos do vestuário e acessórios', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.81-4-00', description: 'Comércio varejista de artigos do vestuário e acessórios', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },

  { code: '47.89-0', description: 'Comércio varejista de outros produtos não especificados anteriormente', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.89-0-01', description: 'Comércio varejista de suvenires, bijuterias e artesanatos', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },
  { code: '47.89-0-05', description: 'Comércio varejista de produtos saneantes domissanitários', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'I', presumedProfitRate: { irpj: 0.08, csll: 0.12 }, activityType: 'commerce' },

  // --- SEÇÃO J: INFORMAÇÃO E COMUNICAÇÃO (SERVIÇOS) ---
  { code: '62.01-5', description: 'Desenvolvimento de programas de computador', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.01-5-01', description: 'Desenvolvimento de programas de computador sob encomenda', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.01-5-02', description: 'Web design', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.02-3', description: 'Desenvolvimento e licenciamento de programas de computador customizáveis', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.02-3-00', description: 'Desenvolvimento e licenciamento de programas de computador customizáveis', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.04-0', description: 'Consultoria em tecnologia da informação', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.04-0-00', description: 'Consultoria em tecnologia da informação', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.09-1', description: 'Suporte técnico, manutenção e outros serviços em tecnologia da informação', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '62.09-1-00', description: 'Suporte técnico, manutenção e outros serviços em tecnologia da informação', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '63.11-9', description: 'Tratamento de dados, provedores de serviços de aplicação e serviços de hospedagem na internet', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '63.11-9-00', description: 'Tratamento de dados, provedores de serviços de aplicação e serviços de hospedagem na internet', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  
  // --- SEÇÃO M: ATIVIDADES PROFISSIONAIS, CIENTÍFICAS E TÉCNICAS (SERVIÇOS) ---
  { code: '69.11-7', description: 'Atividades jurídicas', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '69.11-7-01', description: 'Serviços advocatícios', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'IV', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '69.20-6', description: 'Atividades de contabilidade, consultoria e auditoria contábil e tributária', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '69.20-6-01', description: 'Atividades de contabilidade', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '69.20-6-02', description: 'Atividades de consultoria e auditoria contábil e tributária', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '70.20-4', description: 'Atividades de consultoria em gestão empresarial', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '70.20-4-00', description: 'Atividades de consultoria em gestão empresarial', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '71.11-1', description: 'Serviços de arquitetura', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '71.11-1-00', description: 'Serviços de arquitetura', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '71.12-0', description: 'Serviços de engenharia', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '71.12-0-00', description: 'Serviços de engenharia', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '73.11-4', description: 'Agências de publicidade', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '73.11-4-00', description: 'Agências de publicidade', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '73.19-0', description: 'Atividades de publicidade não especificadas anteriormente', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '73.19-0-02', description: 'Promoção de vendas', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '73.19-0-03', description: 'Marketing direto', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  
  // --- SEÇÃO Q: SAÚDE HUMANA E SERVIÇOS SOCIAIS (SERVIÇOS) ---
  { code: '86.30-5', description: 'Atividades de atenção ambulatorial executadas por médicos e odontólogos', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.30-5-01', description: 'Atividade médica ambulatorial com recursos para realização de procedimentos cirúrgicos', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.30-5-02', description: 'Atividade médica ambulatorial com recursos para realização de exames complementares', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.30-5-03', description: 'Atividade médica ambulatorial restrita a consultas', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.30-5-04', description: 'Atividade odontológica', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.50-0', description: 'Atividades de profissionais da área de saúde, exceto médicos e odontólogos', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.50-0-02', description: 'Atividades de fonoaudiologia', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.50-0-03', description: 'Atividades de psicologia e psicanálise', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '86.50-0-04', description: 'Atividades de fisioterapia', type: 'subclasse', isSelectable: true, isMeiAllowed: false, simplesAnnex: 'V', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },

  // --- SEÇÃO S: OUTRAS ATIVIDADES DE SERVIÇOS ---
  { code: '96.02-5', description: 'Cabeleireiros e outras atividades de tratamento de beleza', type: 'classe', isSelectable: false, isMeiAllowed: false, simplesAnnex: null, presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '96.02-5-01', description: 'Cabeleireiros, manicure e pedicure', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
  { code: '96.02-5-02', description: 'Atividades de estética e outros serviços de cuidados com a beleza', type: 'subclasse', isSelectable: true, isMeiAllowed: true, simplesAnnex: 'III', presumedProfitRate: { irpj: 0.32, csll: 0.32 }, activityType: 'service' },
];

export const findCnaeByCode = (code: string): Cnae | null => {
  return CNAE_DATABASE.find(c => c.code === code && c.isSelectable) || null;
};

/** CNAE de 7 dígitos ("6201501") no formato da lista ("62.01-5-01"). */
export const formatCnae = (digits: string): string => {
  const d = (digits || "").replace(/\D/g, "");
  return d.length === 7 ? `${d.slice(0, 2)}.${d.slice(2, 4)}-${d.slice(4, 5)}-${d.slice(5)}` : digits;
};

/** Busca por código ou descrição; as classes aparecem junto das subclasses para dar contexto. */
export const searchCnae = (query: string): Cnae[] => {
  if (!query || query.length < 2) return [];
  const q = query.toLowerCase();
  const map = new Map<string, Cnae>();
  for (const m of CNAE_DATABASE.filter((c) => c.code.startsWith(q) || c.code.replace(/\D/g, "").startsWith(q.replace(/\D/g, "") || "#") || c.description.toLowerCase().includes(q))) {
    map.set(m.code, m);
    if (m.isSelectable) {
      const parent = CNAE_DATABASE.find((c) => c.code === m.code.substring(0, m.code.lastIndexOf("-")) && !c.isSelectable);
      if (parent) map.set(parent.code, parent);
    } else {
      CNAE_DATABASE.filter((c) => c.code.startsWith(m.code + "-") && c.isSelectable).forEach((c) => map.set(c.code, c));
    }
  }
  return Array.from(map.values()).sort((a, b) => a.code.localeCompare(b.code));
};
