import unittest
from malecns_backend.api.routes.projection import WallView


class Projection(unittest.TestCase):
    def test_only_current_home_can_change_the_view(self):
        wall=WallView()
        scene=dict(graph='a'*64,lang='zh',pose=[0,0,1],region=None,path=[],basis=None,map=None,help=False,finder=None)
        empty=dict(rows=[],scroll=0,anchor=None,bottom=True)
        a=wall.write({'open':True})[1]['writer']
        self.assertEqual(wall.write(dict(writer=a,scene=scene))[0],200)
        b=wall.write({'open':True})[1]
        self.assertEqual(b['scene'],scene)
        self.assertEqual(wall.write(dict(writer=a,chat=empty))[0],409)
        self.assertEqual(wall.write(dict(writer=b['writer'],chat=empty))[0],200)
        self.assertEqual(wall.read(1),{'rev':2,'chat':empty})
        self.assertEqual(wall.read(-1),{'rev':2,'scene':scene,'chat':empty})
        for invalid in [dict(press='forward'),dict(scene={**scene,'pose':[0,0,float('nan')]}),
                        dict(chat={**empty,'draft':'do not project'})]:
            with self.assertRaises(ValueError):wall.write({'writer':b['writer'],**invalid})
        self.assertEqual(wall.rev,2)
