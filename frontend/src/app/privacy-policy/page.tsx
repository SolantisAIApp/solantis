// Routes the user to the externally hosted privacy policy.

import { Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { ExternalLink } from 'lucide-react';

const PrivacyPolicyPage = () => {
  const url = process.env.NEXT_PUBLIC_IUBENDA_PRIVACY_URL;

  return (
    <Card size='md' className='glass-card flex flex-col p-5 sm:p-8 md:p-10'>
      <h1 className='heading-xl mb-6'>Privacy Policy</h1>
      {url ? (
        <Button asChild className='w-fit'>
          <a href={url} target='_blank' rel='noopener noreferrer'>
            See Privacy Policy
            <ExternalLink className='ml-2 h-4 w-4' />
          </a>
        </Button>
      ) : (
        <p className='text-sm text-muted-foreground'>
          Privacy policy link not configured.
        </p>
      )}
    </Card>
  );
};

export default PrivacyPolicyPage;
