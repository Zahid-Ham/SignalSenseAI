import PublicLayout from '@/layouts/PublicLayout.jsx';
import BenefitStrip from './sections/BenefitStrip.jsx';
import HeroSection from './sections/HeroSection.jsx';
import ProblemSection from './sections/ProblemSection.jsx';

export default function LandingPage() {
  return (
    <PublicLayout>
      <HeroSection />
      <BenefitStrip />
      <ProblemSection />
    </PublicLayout>
  );
}
