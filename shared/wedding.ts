/** Confirmed wedding details and user-authorized, metadata-stripped display assets. */
export const wedding = {
  groomName: '刘柏君',
  brideName: '张丽莎',
  /** ISO time with the wedding's local timezone. */
  date: '2027-01-31T12:08:00+08:00',
  venue: {
    city: '绵阳市',
    name: '宝格利雅国际宴会中心（绵阳经开店）',
    hall: '二楼永恒之光厅',
    address: '四川省绵阳市涪城区塘汛街道南红街5-2号(三汇英郡3号门旁)',
    lat: 0,
    lng: 0,
  },
  contacts: [
    { name: '刘柏君', phone: '13660235533' },
    { name: '张丽莎', phone: '15776465646' },
  ],
  coverTitle: '共赴佳期',
  invitationText: '佳期如梦，与你分享我们的故事',
  closingText: '佳期永驻，期待与你共同珍藏这一天',
  story: '',
  schedule: [{ time: '12:08', title: '午宴' }],
  images: {
    cover: '/assets/wedding/couple-portrait.webp',
    checkin: '/assets/wedding/couple-portrait.webp',
    detail: '/assets/wedding/couple-studio.webp',
    gallery: [
      '/assets/wedding/gallery-01.webp',
      '/assets/wedding/gallery-02.webp',
      '/assets/wedding/gallery-03.webp',
      '/assets/wedding/gallery-04.webp',
      '/assets/wedding/gallery-05.webp',
    ],
  },
  // Output compositions have their own approved photo bindings; page imagery can change independently.
  outputImages: {
    share: '/assets/wedding/couple-portrait.webp',
    sign: '/assets/wedding/couple-portrait.webp',
    table: '/assets/wedding/couple-studio.webp',
  },
} as const;

export type Wedding = typeof wedding;
